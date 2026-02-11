"""
RTSP Recorder - Ghi video clip và chụp snapshot từ camera IP qua FFmpeg.
"""
import asyncio
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path

from .base import CameraConfig

logger = logging.getLogger("cam2telegram.recorder")


class RTSPRecorder:
    """Ghi video và chụp ảnh từ RTSP stream bằng FFmpeg."""

    def __init__(self, camera: CameraConfig, temp_dir: str = "./recordings") -> None:
        self.camera = camera
        self.temp_dir = Path(temp_dir) / self._safe_name(camera.name)
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self._ffmpeg_path = self._find_ffmpeg()

    @staticmethod
    def _safe_name(name: str) -> str:
        """Chuyển tên camera thành tên thư mục hợp lệ."""
        return "".join(c if c.isalnum() or c in "-_" else "_" for c in name)

    @staticmethod
    def _find_ffmpeg() -> str:
        """Tìm đường dẫn FFmpeg."""
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError(
                "FFmpeg không tìm thấy! Vui lòng cài đặt FFmpeg:\n"
                "  macOS: brew install ffmpeg\n"
                "  Ubuntu: sudo apt install ffmpeg\n"
                "  Windows: https://ffmpeg.org/download.html"
            )
        return ffmpeg

    def _timestamp(self) -> str:
        """Tạo timestamp cho tên file."""
        return datetime.now().strftime("%Y%m%d_%H%M%S")

    async def capture_snapshot(self) -> str | None:
        """Chụp 1 frame JPEG từ RTSP stream.

        Returns:
            Đường dẫn file ảnh nếu thành công, None nếu thất bại.
        """
        filename = f"snapshot_{self._timestamp()}.jpg"
        output_path = str(self.temp_dir / filename)

        cmd = [
            self._ffmpeg_path,
            "-y",                      # Ghi đè file cũ
            "-rtsp_transport", "tcp",  # Dùng TCP cho RTSP (ổn định hơn)
            "-i", self.camera.rtsp_url,
            "-frames:v", "1",          # Chỉ lấy 1 frame
            "-q:v", "2",               # Chất lượng JPEG (1=tốt nhất, 31=xấu nhất)
            output_path,
        ]

        try:
            logger.info("[%s] Đang chụp snapshot...", self.camera.name)
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)

            if proc.returncode == 0 and os.path.exists(output_path):
                file_size = os.path.getsize(output_path)
                logger.info(
                    "[%s] Snapshot OK: %s (%.1f KB)",
                    self.camera.name,
                    filename,
                    file_size / 1024,
                )
                return output_path
            else:
                logger.error(
                    "[%s] Snapshot thất bại (code %s): %s",
                    self.camera.name,
                    proc.returncode,
                    stderr.decode(errors="replace")[-200:],
                )
                return None

        except asyncio.TimeoutError:
            logger.error("[%s] Snapshot timeout (30s)", self.camera.name)
            return None
        except Exception as e:
            logger.error("[%s] Snapshot error: %s", self.camera.name, e)
            return None

    async def record_clip(self, duration: int = 60) -> str | None:
        """Ghi video clip từ RTSP stream.

        Args:
            duration: Thời lượng clip (giây)

        Returns:
            Đường dẫn file video nếu thành công, None nếu thất bại.
        """
        filename = f"clip_{self._timestamp()}_{duration}s.mp4"
        output_path = str(self.temp_dir / filename)

        cmd = [
            self._ffmpeg_path,
            "-y",
            "-rtsp_transport", "tcp",
            "-i", self.camera.rtsp_url,
            "-t", str(duration),        # Thời lượng ghi
            "-c:v", "libx264",          # Chuyển đổi sang H.264 (Telegram compatible)
            "-preset", "fast",          # Cân bằng tốc độ/chất lượng
            "-crf", "23",               # Chất lượng (18=cao, 23=vừa, 28=thấp)
            "-pix_fmt", "yuv420p",      # Pixel format tương thích
            "-c:a", "aac",              # Audio codec
            "-movflags", "+faststart",  # Tối ưu cho streaming
            output_path,
        ]

        try:
            logger.info(
                "[%s] Đang ghi clip %ds...", self.camera.name, duration
            )
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            # Timeout = duration + 30s buffer cho kết nối
            _, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=duration + 30
            )

            if proc.returncode == 0 and os.path.exists(output_path):
                file_size = os.path.getsize(output_path)
                logger.info(
                    "[%s] Clip OK: %s (%.1f MB)",
                    self.camera.name,
                    filename,
                    file_size / (1024 * 1024),
                )
                return output_path
            else:
                logger.error(
                    "[%s] Ghi clip thất bại (code %s): %s",
                    self.camera.name,
                    proc.returncode,
                    stderr.decode(errors="replace")[-300:],
                )
                return None

        except asyncio.TimeoutError:
            logger.error(
                "[%s] Ghi clip timeout (%ds)", self.camera.name, duration + 30
            )
            return None
        except Exception as e:
            logger.error("[%s] Ghi clip error: %s", self.camera.name, e)
            return None

    async def test_connection(self) -> bool:
        """Kiểm tra kết nối RTSP tới camera.

        Returns:
            True nếu kết nối thành công.
        """
        cmd = [
            self._ffmpeg_path,
            "-rtsp_transport", "tcp",
            "-i", self.camera.rtsp_url,
            "-t", "1",
            "-f", "null",
            "-",
        ]

        try:
            logger.info("[%s] Đang kiểm tra kết nối RTSP...", self.camera.name)
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=15)

            if proc.returncode == 0:
                logger.info("[%s] ✅ Kết nối RTSP OK!", self.camera.name)
                return True
            else:
                stderr_text = stderr.decode(errors="replace")
                logger.error(
                    "[%s] ❌ Kết nối RTSP thất bại: %s",
                    self.camera.name,
                    stderr_text[-200:],
                )
                return False

        except asyncio.TimeoutError:
            logger.error("[%s] ❌ Kết nối RTSP timeout", self.camera.name)
            return False
        except Exception as e:
            logger.error("[%s] ❌ RTSP error: %s", self.camera.name, e)
            return False
