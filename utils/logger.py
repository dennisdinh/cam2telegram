"""
Logger setup cho cam2telegram
"""
import logging
import sys
from pathlib import Path


def setup_logger(
    name: str = "cam2telegram",
    level: str = "INFO",
    log_file: str | None = None,
) -> logging.Logger:
    """Tạo và cấu hình logger.

    Args:
        name: Tên logger
        level: Mức độ log (DEBUG, INFO, WARNING, ERROR)
        log_file: Đường dẫn file log (nếu muốn ghi ra file)

    Returns:
        Logger đã được cấu hình
    """
    logger = logging.getLogger(name)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    # Xóa handler cũ (tránh duplicate khi gọi lại)
    logger.handlers.clear()

    # Formatter
    fmt = logging.Formatter(
        "[%(asctime)s] %(levelname)-8s %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Console handler
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    logger.addHandler(console)

    # File handler (nếu có)
    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)

    return logger
