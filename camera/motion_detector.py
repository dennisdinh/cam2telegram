"""
Motion Detector - Phát hiện chuyển động từ RTSP stream bằng OpenCV.
"""
import asyncio
import logging
import time
from datetime import datetime
from typing import Callable, Awaitable

import cv2
import numpy as np

from .base import CameraConfig

logger = logging.getLogger("cam2telegram.motion")


class MotionDetector:
    """Phát hiện chuyển động từ RTSP stream bằng OpenCV.

    Sử dụng phương pháp so sánh frame liên tiếp (frame differencing)
    với background subtraction để phát hiện motion.
    """

    def __init__(
        self,
        camera: CameraConfig,
        sensitivity: int = 25,
        cooldown: int = 30,
        min_area_percent: float = 0.5,
        schedule_start: str = "",
        schedule_end: str = "",
    ) -> None:
        """
        Args:
            camera: Cấu hình camera
            sensitivity: Độ nhạy (1-100, càng thấp càng nhạy)
            cooldown: Thời gian chờ giữa 2 lần phát hiện (giây)
            min_area_percent: % diện tích tối thiểu để tính là motion
            schedule_start: Giờ bắt đầu (HH:MM), vd "18:00"
            schedule_end: Giờ kết thúc (HH:MM), vd "08:00"
        """
        self.camera = camera
        # Chuyển sensitivity (1-100) sang threshold cho cv2 (255 -> 1)
        self.threshold = max(5, int(sensitivity * 2.55))
        self.cooldown = cooldown
        self.min_area_percent = min_area_percent
        self.schedule_start = schedule_start
        self.schedule_end = schedule_end
        self._running = False
        self._last_motion_time = 0.0

    async def watch(
        self,
        on_motion: Callable[[str], Awaitable[None]],
        check_interval: float = 0.5,
    ) -> None:
        """Theo dõi RTSP stream và gọi callback khi phát hiện motion.

        Args:
            on_motion: Async callback, nhận camera name làm tham số
            check_interval: Khoảng cách giữa các lần kiểm tra (giây)
        """
        self._running = True
        rtsp_url = self.camera.rtsp_url_sub or self.camera.rtsp_url

        logger.info(
            "[%s] Bắt đầu theo dõi chuyển động (sensitivity=%d, cooldown=%ds%s)",
            self.camera.name,
            int(self.threshold / 2.55),
            self.cooldown,
            f", lịch: {self.schedule_start}-{self.schedule_end}" if self.schedule_start else ", 24/7",
        )

        while self._running:
            # Kiểm tra lịch hoạt động
            if not self._is_in_schedule():
                await asyncio.sleep(60)  # Chờ 1 phút rồi kiểm tra lại
                continue

            cap = None
            try:
                cap = await self._open_stream(rtsp_url)
                if cap is None:
                    logger.warning(
                        "[%s] Không thể mở stream, thử lại sau 10s...",
                        self.camera.name,
                    )
                    await asyncio.sleep(10)
                    continue

                prev_gray = None

                while self._running:
                    ret, frame = await asyncio.to_thread(cap.read)
                    if not ret or frame is None:
                        logger.warning(
                            "[%s] Mất frame, đang reconnect...",
                            self.camera.name,
                        )
                        break

                    # Resize để giảm tải CPU
                    small = cv2.resize(frame, (320, 240))
                    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                    gray = cv2.GaussianBlur(gray, (21, 21), 0)

                    if prev_gray is None:
                        prev_gray = gray
                        await asyncio.sleep(check_interval)
                        continue

                    # So sánh 2 frame
                    delta = cv2.absdiff(prev_gray, gray)
                    thresh = cv2.threshold(
                        delta, self.threshold, 255, cv2.THRESH_BINARY
                    )[1]
                    thresh = cv2.dilate(thresh, None, iterations=2)

                    # Tính % diện tích có chuyển động
                    motion_area = np.count_nonzero(thresh)
                    total_area = thresh.shape[0] * thresh.shape[1]
                    motion_percent = (motion_area / total_area) * 100

                    if motion_percent >= self.min_area_percent:
                        now = time.time()
                        if now - self._last_motion_time >= self.cooldown:
                            self._last_motion_time = now
                            logger.info(
                                "[%s] 🚨 Phát hiện chuyển động! (%.1f%% diện tích)",
                                self.camera.name,
                                motion_percent,
                            )
                            # Gọi callback không blocking
                            asyncio.create_task(
                                self._safe_callback(on_motion, self.camera.name)
                            )

                    prev_gray = gray
                    await asyncio.sleep(check_interval)

            except asyncio.CancelledError:
                logger.info("[%s] Motion detector bị cancel", self.camera.name)
                break
            except Exception as e:
                logger.error(
                    "[%s] Motion detector error: %s, thử lại sau 10s...",
                    self.camera.name,
                    e,
                )
                await asyncio.sleep(10)
            finally:
                if cap is not None:
                    cap.release()

        logger.info("[%s] Motion detector đã dừng", self.camera.name)

    async def _open_stream(self, url: str) -> cv2.VideoCapture | None:
        """Mở RTSP stream trong thread riêng (tránh block event loop)."""
        def _open():
            cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
            # Giảm buffer để giảm latency
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            if cap.isOpened():
                return cap
            cap.release()
            return None

        return await asyncio.to_thread(_open)

    async def _safe_callback(
        self,
        callback: Callable[[str], Awaitable[None]],
        camera_name: str,
    ) -> None:
        """Gọi callback an toàn, bắt mọi exception."""
        try:
            await callback(camera_name)
        except Exception as e:
            logger.error(
                "[%s] Motion callback error: %s", camera_name, e
            )

    def _is_in_schedule(self) -> bool:
        """Kiểm tra thời gian hiện tại có nằm trong lịch hoạt động không.

        Hỗ trợ khoảng thời gian qua đêm, vd: 18:00 -> 08:00.
        Nếu không cấu hình schedule thì luôn trả về True (chạy 24/7).
        """
        if not self.schedule_start or not self.schedule_end:
            return True

        try:
            now = datetime.now().time()
            start = datetime.strptime(self.schedule_start, "%H:%M").time()
            end = datetime.strptime(self.schedule_end, "%H:%M").time()

            if start <= end:
                # Cùng ngày: vd 08:00 -> 18:00
                return start <= now <= end
            else:
                # Qua đêm: vd 18:00 -> 08:00
                return now >= start or now <= end

        except ValueError:
            logger.warning(
                "[%s] Lịch không hợp lệ: %s -> %s, chạy 24/7",
                self.camera.name,
                self.schedule_start,
                self.schedule_end,
            )
            return True

    def stop(self) -> None:
        """Dừng theo dõi."""
        self._running = False
        logger.info("[%s] Đang dừng motion detector...", self.camera.name)
