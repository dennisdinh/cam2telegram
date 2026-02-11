#!/usr/bin/env python3
"""
Camera to Telegram - Main Orchestrator

Tự động thu video/ảnh từ camera Imou và Yoosee,
đẩy lên Telegram channel/group để lưu trữ.

Pipeline: Camera → Ghi clip → Queue → Upload workers → Telegram

Sử dụng:
    python main.py                  # Chạy bình thường
    python main.py --test-connection  # Kiểm tra kết nối RTSP
    python main.py --test-snapshot    # Chụp snapshot test
    python main.py --test-upload      # Upload file test lên Telegram
"""
import argparse
import asyncio
import builtins
import logging
import os
import signal
import sys
from datetime import datetime
from pathlib import Path

# Fix: VS Code terminal gửi ký tự \r (^M) khi nhấn Enter,
# khiến Pyrogram không đọc được input (SĐT, OTP).
# Monkey-patch input() để loại bỏ \r.
_original_input = builtins.input
def _clean_input(prompt=""):
    result = _original_input(prompt)
    return result.strip().replace("\r", "")
builtins.input = _clean_input

# Python 3.12+ removed implicit event loop creation in get_event_loop().
# Pyrogram's module-level code calls get_event_loop() during import,
# so we must ensure a loop exists before importing Pyrogram.
try:
    asyncio.get_event_loop()
except RuntimeError:
    asyncio.set_event_loop(asyncio.new_event_loop())

import yaml

from camera.base import CameraConfig
from camera.rtsp_recorder import RTSPRecorder
from camera.motion_detector import MotionDetector
from telegram_uploader.uploader import TelegramUploader
from utils.logger import setup_logger

logger = logging.getLogger("cam2telegram")


# ──────────────────────────────────────────────
# Config loader
# ──────────────────────────────────────────────

def load_config(path: str = "config.yaml") -> dict:
    """Đọc file cấu hình YAML."""
    config_path = Path(path)
    if not config_path.exists():
        print(f"❌ Không tìm thấy file cấu hình: {path}")
        print("   Hãy copy config.yaml.example thành config.yaml và điền thông tin.")
        sys.exit(1)

    with open(config_path, encoding="utf-8") as f:
        config = yaml.safe_load(f)

    # Validate
    tg = config.get("telegram", {})
    if not tg.get("api_id") or tg["api_id"] == "YOUR_API_ID":
        print("❌ Chưa cấu hình Telegram API ID trong config.yaml")
        print("   Lấy api_id và api_hash từ https://my.telegram.org")
        sys.exit(1)

    cameras = config.get("cameras", [])
    if not cameras:
        print("❌ Chưa cấu hình camera nào trong config.yaml")
        sys.exit(1)

    return config


# ──────────────────────────────────────────────
# Helper functions
# ──────────────────────────────────────────────

def make_caption(camera_name: str, event_type: str = "📹 Clip") -> str:
    """Tạo caption cho file upload."""
    timestamp = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    return f"{event_type} | {camera_name}\n🕐 {timestamp}"


def cleanup_old_files(temp_dir: str, max_size_mb: int) -> None:
    """Xóa file cũ nếu thư mục tạm vượt quá giới hạn."""
    temp_path = Path(temp_dir)
    if not temp_path.exists():
        return

    # Tính tổng dung lượng
    files = sorted(temp_path.rglob("*"), key=lambda f: f.stat().st_mtime)
    total_size = sum(f.stat().st_size for f in files if f.is_file())
    max_bytes = max_size_mb * 1024 * 1024

    while total_size > max_bytes and files:
        old_file = files.pop(0)
        if old_file.is_file():
            size = old_file.stat().st_size
            old_file.unlink()
            total_size -= size
            logger.debug("🗑️ Xóa file cũ: %s", old_file)


def _is_in_time_range(start: str, end: str) -> bool:
    """Kiểm tra thời gian hiện tại có nằm trong khoảng start-end không.

    Hỗ trợ qua đêm (vd: 18:00 -> 08:00).
    Nếu start/end rỗng thì luôn True (24/7).
    """
    if not start or not end:
        return True
    try:
        now = datetime.now().time()
        t_start = datetime.strptime(start, "%H:%M").time()
        t_end = datetime.strptime(end, "%H:%M").time()

        if t_start <= t_end:
            return t_start <= now <= t_end
        else:
            return now >= t_start or now <= t_end
    except ValueError:
        return True


# ──────────────────────────────────────────────
# Upload Queue & Workers
# ──────────────────────────────────────────────

# Mỗi item trong queue là dict:
# {"type": "video"|"photo", "path": str, "caption": str}


async def upload_worker(
    uploader: TelegramUploader,
    queue: asyncio.Queue,
    worker_id: int = 1,
) -> None:
    """Worker lấy file từ queue và upload lên Telegram.

    Chạy liên tục, không phụ thuộc vào tốc độ ghi hình.
    """
    logger.info("📤 Upload worker #%d đã sẵn sàng", worker_id)
    while True:
        try:
            item = await queue.get()

            if item is None:  # Poison pill → shutdown
                queue.task_done()
                break

            file_type = item.get("type", "video")
            file_path = item.get("path", "")
            caption = item.get("caption", "")

            if file_type == "photo":
                await uploader.upload_photo(file_path, caption)
            else:
                await uploader.upload_video(file_path, caption)

            queue.task_done()

            # Log queue size nếu còn tồn đọng
            qsize = queue.qsize()
            if qsize > 0:
                logger.info("📋 Còn %d file trong hàng đợi upload", qsize)

        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error("Upload worker #%d error: %s", worker_id, e)
            try:
                queue.task_done()
            except ValueError:
                pass


# ──────────────────────────────────────────────
# Task runners (đẩy vào queue, không chờ upload)
# ──────────────────────────────────────────────

async def snapshot_loop(
    recorder: RTSPRecorder,
    queue: asyncio.Queue,
    interval: int,
) -> None:
    """Chụp snapshot định kỳ → đẩy vào queue."""
    logger.info(
        "[%s] Snapshot mỗi %ds",
        recorder.camera.name,
        interval,
    )
    while True:
        try:
            photo_path = await recorder.capture_snapshot()
            if photo_path:
                caption = make_caption(recorder.camera.name, "📷 Snapshot")
                await queue.put({"type": "photo", "path": photo_path, "caption": caption})
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error("[%s] Snapshot error: %s", recorder.camera.name, e)
        await asyncio.sleep(interval)


async def continuous_recording_loop(
    recorder: RTSPRecorder,
    queue: asyncio.Queue,
    clip_duration: int,
    schedule_start: str = "",
    schedule_end: str = "",
) -> None:
    """Ghi clip liên tục không gián đoạn → đẩy vào queue.

    Clip kế tiếp bắt đầu ngay sau khi clip trước ghi xong.
    Upload chạy song song qua queue, không block ghi hình.
    """
    schedule_info = f", lịch: {schedule_start}-{schedule_end}" if schedule_start else ", 24/7"
    logger.info(
        "[%s] Ghi hình liên tục (clip %ds%s)",
        recorder.camera.name,
        clip_duration,
        schedule_info,
    )
    while True:
        try:
            # Kiểm tra lịch hoạt động
            if not _is_in_time_range(schedule_start, schedule_end):
                await asyncio.sleep(60)
                continue

            # Ghi clip
            clip_path = await recorder.record_clip(clip_duration)
            if clip_path:
                caption = make_caption(recorder.camera.name, "📹 Clip")
                await queue.put({"type": "video", "path": clip_path, "caption": caption})

            # Clip kế tiếp bắt đầu ngay (không sleep!)
            # → Ghi hình liên tục, không bỏ sót

        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(
                "[%s] Recording error: %s, thử lại sau 5s...",
                recorder.camera.name,
                e,
            )
            await asyncio.sleep(5)


async def motion_recording(
    recorder: RTSPRecorder,
    queue: asyncio.Queue,
    uploader: TelegramUploader,
    clip_duration: int,
    camera_name: str,
) -> None:
    """Callback khi phát hiện chuyển động: ghi clip → đẩy vào queue."""
    try:
        # Thông báo motion ngay lập tức (không qua queue)
        await uploader.send_message(
            f"🚨 **Phát hiện chuyển động!**\n"
            f"📹 Camera: {camera_name}\n"
            f"🕐 {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}\n"
            f"Đang ghi clip {clip_duration}s..."
        )

        clip_path = await recorder.record_clip(clip_duration)
        if clip_path:
            caption = make_caption(camera_name, "🚨 Motion detected")
            await queue.put({"type": "video", "path": clip_path, "caption": caption})

    except Exception as e:
        logger.error("[%s] Motion recording error: %s", camera_name, e)


# ──────────────────────────────────────────────
# Test commands
# ──────────────────────────────────────────────

async def test_connection(config: dict) -> None:
    """Kiểm tra kết nối RTSP tới tất cả camera."""
    cameras = [CameraConfig.from_dict(c) for c in config["cameras"]]
    print("\n🔍 Kiểm tra kết nối RTSP...\n")

    for cam in cameras:
        recorder = RTSPRecorder(cam, config["storage"]["temp_dir"])
        result = await recorder.test_connection()
        status = "✅ OK" if result else "❌ FAIL"
        print(f"  {status} - {cam.name} ({cam.type})")

    print()


async def test_snapshot(config: dict) -> None:
    """Chụp snapshot test từ tất cả camera."""
    cameras = [CameraConfig.from_dict(c) for c in config["cameras"]]
    print("\n📷 Chụp snapshot test...\n")

    for cam in cameras:
        recorder = RTSPRecorder(cam, config["storage"]["temp_dir"])
        path = await recorder.capture_snapshot()
        if path:
            print(f"  ✅ {cam.name}: {path}")
        else:
            print(f"  ❌ {cam.name}: Thất bại")

    print()


async def test_upload(config: dict) -> None:
    """Upload file test lên Telegram."""
    tg = config["telegram"]
    uploader = TelegramUploader(
        api_id=tg["api_id"],
        api_hash=tg["api_hash"],
        chat_id=tg["chat_id"],
        phone_number=tg.get("phone_number", ""),
        auto_cleanup=False,
    )

    print("\n📤 Test upload Telegram...\n")
    await uploader.start()

    # Gửi tin nhắn test
    ok = await uploader.send_message(
        "🤖 **Camera to Telegram**\n"
        f"✅ Kết nối thành công!\n"
        f"🕐 {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"
    )
    if ok:
        print("  ✅ Gửi tin nhắn test thành công!")
    else:
        print("  ❌ Gửi tin nhắn thất bại")

    # Thử chụp + upload snapshot
    cameras = [CameraConfig.from_dict(c) for c in config["cameras"]]
    for cam in cameras:
        recorder = RTSPRecorder(cam, config["storage"]["temp_dir"])
        path = await recorder.capture_snapshot()
        if path:
            caption = make_caption(cam.name, "📷 Snapshot test")
            result = await uploader.upload_photo(path, caption)
            if result:
                print(f"  ✅ Upload snapshot từ {cam.name} thành công!")
            else:
                print(f"  ❌ Upload snapshot từ {cam.name} thất bại")

    await uploader.stop()
    print()


# ──────────────────────────────────────────────
# Main
# ──────────────────────────────────────────────

async def main(config: dict) -> None:
    """Chạy hệ thống chính.

    Kiến trúc pipeline:
        Camera → Record clip → asyncio.Queue → Upload workers → Telegram

    Ghi hình và upload chạy SONG SONG:
    - Recording loop ghi clip liên tục, đẩy vào queue
    - Upload workers lấy từ queue và upload
    - Không có khoảng trống giữa các clip
    """
    tg = config["telegram"]
    rec_cfg = config["recording"]
    storage_cfg = config["storage"]

    # Tạo thư mục tạm
    os.makedirs(storage_cfg["temp_dir"], exist_ok=True)

    # Tạo upload queue (giới hạn 100 file để tránh tràn bộ nhớ)
    upload_q: asyncio.Queue = asyncio.Queue(maxsize=100)

    # Khởi tạo Telegram uploader
    uploader = TelegramUploader(
        api_id=tg["api_id"],
        api_hash=tg["api_hash"],
        chat_id=tg["chat_id"],
        phone_number=tg.get("phone_number", ""),
        auto_cleanup=storage_cfg.get("auto_cleanup", True),
    )
    await uploader.start()

    # Thông báo khởi động
    cameras = [CameraConfig.from_dict(c) for c in config["cameras"]]
    clip_dur = rec_cfg["clip_duration"]
    cam_list = "\n".join(f"  • {cam.name} ({cam.type})" for cam in cameras)
    await uploader.send_message(
        f"🟢 **Camera to Telegram đã khởi động!**\n\n"
        f"📹 Camera ({len(cameras)}):\n{cam_list}\n\n"
        f"⚙️ Cấu hình:\n"
        f"  • Ghi hình liên tục: clip {clip_dur}s\n"
        f"  • Snapshot: mỗi {rec_cfg['snapshot_interval']}s\n"
        f"  • Motion detection: {'BẬT' if rec_cfg['motion_detection'] else 'TẮT'}\n"
        f"  • Upload workers: 2 (song song)\n"
        f"🕐 {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"
    )

    # Tạo tasks
    tasks = []

    # 2 Upload workers chạy song song
    for i in range(2):
        tasks.append(
            asyncio.create_task(
                upload_worker(uploader, upload_q, worker_id=i + 1),
                name=f"uploader_{i + 1}",
            )
        )

    for cam in cameras:
        recorder = RTSPRecorder(cam, storage_cfg["temp_dir"])

        # Test kết nối trước
        ok = await recorder.test_connection()
        if not ok:
            logger.warning(
                "[%s] ⚠️ Không kết nối được, bỏ qua camera này", cam.name
            )
            continue

        # Snapshot task
        if rec_cfg.get("snapshot_interval", 0) > 0:
            tasks.append(
                asyncio.create_task(
                    snapshot_loop(recorder, upload_q, rec_cfg["snapshot_interval"]),
                    name=f"snapshot_{cam.name}",
                )
            )

        # Continuous recording (ghi liên tục, không gián đoạn)
        if rec_cfg.get("schedule_recording", False):
            tasks.append(
                asyncio.create_task(
                    continuous_recording_loop(
                        recorder,
                        upload_q,
                        clip_dur,
                        schedule_start=rec_cfg.get("recording_schedule_start", ""),
                        schedule_end=rec_cfg.get("recording_schedule_end", ""),
                    ),
                    name=f"recording_{cam.name}",
                )
            )

        # Motion detection task
        if rec_cfg.get("motion_detection", False):
            detector = MotionDetector(
                camera=cam,
                sensitivity=rec_cfg.get("motion_sensitivity", 25),
                cooldown=rec_cfg.get("motion_cooldown", 30),
                schedule_start=rec_cfg.get("motion_schedule_start", ""),
                schedule_end=rec_cfg.get("motion_schedule_end", ""),
            )

            async def on_motion(camera_name: str, _rec=recorder, _dur=clip_dur) -> None:
                await motion_recording(_rec, upload_q, uploader, _dur, camera_name)

            tasks.append(
                asyncio.create_task(
                    detector.watch(on_motion),
                    name=f"motion_{cam.name}",
                )
            )

    if len(tasks) <= 2:  # Chỉ có upload workers, không có camera nào
        logger.error("❌ Không có camera nào kết nối được!")
        await uploader.stop()
        return

    logger.info("🚀 Hệ thống đang chạy với %d tasks...", len(tasks))
    logger.info("   📋 Pipeline: Camera → Ghi clip → Queue → 2 Upload workers")
    logger.info("   Nhấn Ctrl+C để dừng")

    # Chờ tất cả tasks
    shutdown_event = asyncio.Event()

    def handle_signal() -> None:
        logger.info("\n⏹️ Nhận tín hiệu dừng, đang shutdown...")
        shutdown_event.set()
        for t in tasks:
            t.cancel()

    # Đăng ký signal handler
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, handle_signal)

    # Cleanup task: xóa file cũ để không đầy ổ đĩa
    async def cleanup_loop() -> None:
        while not shutdown_event.is_set():
            cleanup_old_files(
                storage_cfg["temp_dir"],
                storage_cfg.get("max_local_size_mb", 500),
            )
            await asyncio.sleep(300)  # Mỗi 5 phút

    tasks.append(asyncio.create_task(cleanup_loop(), name="cleanup"))

    try:
        await asyncio.gather(*tasks, return_exceptions=True)
    except asyncio.CancelledError:
        pass

    # Thông báo tắt
    try:
        await uploader.send_message(
            f"🔴 **Camera to Telegram đã dừng**\n"
            f"🕐 {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"
        )
    except Exception:
        pass

    await uploader.stop()
    logger.info("✅ Đã dừng hệ thống")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Camera to Telegram - Đẩy dữ liệu camera lên Telegram",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Ví dụ:
  python main.py                    # Chạy bình thường
  python main.py --test-connection  # Kiểm tra RTSP
  python main.py --test-snapshot    # Chụp ảnh test
  python main.py --test-upload      # Upload test lên Telegram
  python main.py -c myconfig.yaml   # Dùng file config khác
        """,
    )
    parser.add_argument(
        "-c", "--config",
        default="config.yaml",
        help="Đường dẫn file cấu hình (mặc định: config.yaml)",
    )
    parser.add_argument(
        "--test-connection",
        action="store_true",
        help="Kiểm tra kết nối RTSP tới camera",
    )
    parser.add_argument(
        "--test-snapshot",
        action="store_true",
        help="Chụp snapshot test từ camera",
    )
    parser.add_argument(
        "--test-upload",
        action="store_true",
        help="Upload test lên Telegram",
    )

    args = parser.parse_args()

    # Load config
    cfg = load_config(args.config)

    # Setup logger
    log_cfg = cfg.get("logging", {})
    setup_logger(
        level=log_cfg.get("level", "INFO"),
        log_file=log_cfg.get("file"),
    )

    # Chạy command
    if args.test_connection:
        asyncio.run(test_connection(cfg))
    elif args.test_snapshot:
        asyncio.run(test_snapshot(cfg))
    elif args.test_upload:
        asyncio.run(test_upload(cfg))
    else:
        asyncio.run(main(cfg))
