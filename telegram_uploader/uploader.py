"""
Telegram Uploader - Upload video/ảnh lên Telegram channel qua Pyrogram (MTProto).
Hỗ trợ file tới 2GB (vượt giới hạn 50MB của Bot API).
"""
import asyncio
import logging
import os
from pathlib import Path

from pyrogram import Client
from pyrogram.errors import FloodWait, RPCError

logger = logging.getLogger("cam2telegram.uploader")


class TelegramUploader:
    """Upload file media lên Telegram channel/group."""

    def __init__(
        self,
        api_id: str,
        api_hash: str,
        chat_id: int,
        phone_number: str = "",
        session_name: str = "cam2telegram",
        auto_cleanup: bool = True,
    ) -> None:
        """
        Args:
            api_id: Telegram API ID từ my.telegram.org
            api_hash: Telegram API Hash từ my.telegram.org
            chat_id: ID của channel/group để upload
            phone_number: Số điện thoại (tránh interactive prompt)
            session_name: Tên session Pyrogram
            auto_cleanup: Tự động xóa file sau khi upload thành công
        """
        self.chat_id = chat_id
        self.auto_cleanup = auto_cleanup

        client_kwargs = {
            "name": session_name,
            "api_id": int(api_id),
            "api_hash": api_hash,
            "workdir": ".",
        }
        if phone_number:
            client_kwargs["phone_number"] = phone_number

        self._client = Client(**client_kwargs)
        self._started = False

    async def start(self) -> None:
        """Khởi động Pyrogram client.

        Lần đầu chạy sẽ yêu cầu nhập số điện thoại + OTP.
        Sau đó session được lưu tự động.
        """
        if not self._started:
            logger.info("Đang kết nối Telegram...")
            await self._client.start()
            me = await self._client.get_me()
            logger.info("✅ Đã kết nối Telegram: %s (@%s)", me.first_name, me.username)
            self._started = True

            # Resolve peer: Pyrogram cần biết chat trong cache nội bộ
            # trước khi gửi tin nhắn. Fetch dialogs để populate cache.
            await self._resolve_peer()

    async def _resolve_peer(self) -> None:
        """Resolve chat_id trong Pyrogram peer cache."""
        try:
            # Thử resolve trực tiếp trước
            chat = await self._client.get_chat(self.chat_id)
            logger.info("✅ Đã tìm thấy chat: %s", chat.title or chat.id)
            return
        except Exception:
            pass

        # Nếu không được, duyệt qua danh sách dialog để populate cache
        logger.info("Đang tải danh sách chat để tìm peer...")
        found = False
        async for dialog in self._client.get_dialogs():
            if dialog.chat.id == self.chat_id:
                logger.info("✅ Đã tìm thấy chat: %s", dialog.chat.title)
                found = True
                break
        if not found:
            logger.warning(
                "⚠️ Không tìm thấy chat_id %s trong danh sách chat. "
                "Hãy chắc chắn tài khoản đã tham gia group/channel này.",
                self.chat_id,
            )

    async def stop(self) -> None:
        """Dừng Pyrogram client."""
        if self._started:
            await self._client.stop()
            self._started = False
            logger.info("Đã ngắt kết nối Telegram")

    async def upload_video(
        self,
        file_path: str,
        caption: str = "",
        max_retries: int = 3,
    ) -> bool:
        """Upload video lên Telegram.

        Args:
            file_path: Đường dẫn file video
            caption: Caption cho video
            max_retries: Số lần thử lại nếu thất bại

        Returns:
            True nếu upload thành công
        """
        if not os.path.exists(file_path):
            logger.error("File không tồn tại: %s", file_path)
            return False

        file_size = os.path.getsize(file_path)
        file_name = Path(file_path).name
        logger.info(
            "📤 Đang upload video: %s (%.1f MB)",
            file_name,
            file_size / (1024 * 1024),
        )

        for attempt in range(1, max_retries + 1):
            try:
                await self._client.send_video(
                    chat_id=self.chat_id,
                    video=file_path,
                    caption=caption or f"📹 {file_name}",
                    supports_streaming=True,
                    progress=self._progress_callback,
                    progress_args=(file_name,),
                )
                logger.info("✅ Upload thành công: %s", file_name)

                if self.auto_cleanup:
                    os.remove(file_path)
                    logger.debug("🗑️ Đã xóa file tạm: %s", file_path)

                return True

            except FloodWait as e:
                logger.warning(
                    "⏳ Telegram flood wait: chờ %ds (lần %d/%d)",
                    e.value,
                    attempt,
                    max_retries,
                )
                await asyncio.sleep(e.value)

            except RPCError as e:
                logger.error(
                    "❌ Telegram RPC error (lần %d/%d): %s",
                    attempt,
                    max_retries,
                    e,
                )
                if attempt < max_retries:
                    await asyncio.sleep(5 * attempt)

            except Exception as e:
                logger.error(
                    "❌ Upload error (lần %d/%d): %s",
                    attempt,
                    max_retries,
                    e,
                )
                if attempt < max_retries:
                    await asyncio.sleep(5 * attempt)

        logger.error("❌ Upload thất bại sau %d lần thử: %s", max_retries, file_name)
        return False

    async def upload_photo(
        self,
        file_path: str,
        caption: str = "",
        max_retries: int = 3,
    ) -> bool:
        """Upload ảnh snapshot lên Telegram.

        Args:
            file_path: Đường dẫn file ảnh
            caption: Caption cho ảnh
            max_retries: Số lần thử lại nếu thất bại

        Returns:
            True nếu upload thành công
        """
        if not os.path.exists(file_path):
            logger.error("File không tồn tại: %s", file_path)
            return False

        file_name = Path(file_path).name
        logger.info("📤 Đang upload snapshot: %s", file_name)

        for attempt in range(1, max_retries + 1):
            try:
                await self._client.send_photo(
                    chat_id=self.chat_id,
                    photo=file_path,
                    caption=caption or f"📷 {file_name}",
                )
                logger.info("✅ Upload snapshot thành công: %s", file_name)

                if self.auto_cleanup:
                    os.remove(file_path)
                    logger.debug("🗑️ Đã xóa file tạm: %s", file_path)

                return True

            except FloodWait as e:
                logger.warning(
                    "⏳ Telegram flood wait: chờ %ds", e.value
                )
                await asyncio.sleep(e.value)

            except RPCError as e:
                logger.error(
                    "❌ Telegram RPC error (lần %d/%d): %s",
                    attempt,
                    max_retries,
                    e,
                )
                if attempt < max_retries:
                    await asyncio.sleep(5 * attempt)

            except Exception as e:
                logger.error(
                    "❌ Upload snapshot error (lần %d/%d): %s",
                    attempt,
                    max_retries,
                    e,
                )
                if attempt < max_retries:
                    await asyncio.sleep(5 * attempt)

        logger.error(
            "❌ Upload snapshot thất bại sau %d lần thử: %s",
            max_retries,
            file_name,
        )
        return False

    async def send_message(self, text: str) -> bool:
        """Gửi tin nhắn text lên Telegram (dùng cho thông báo)."""
        try:
            await self._client.send_message(
                chat_id=self.chat_id,
                text=text,
            )
            return True
        except Exception as e:
            logger.error("❌ Gửi tin nhắn thất bại: %s", e)
            return False

    @staticmethod
    def _progress_callback(current: int, total: int, file_name: str) -> None:
        """Hiển thị tiến trình upload."""
        percent = current * 100 / total
        if int(percent) % 20 == 0:  # Log mỗi 20%
            logger.info(
                "  📊 %s: %.1f%% (%.1f/%.1f MB)",
                file_name,
                percent,
                current / (1024 * 1024),
                total / (1024 * 1024),
            )
