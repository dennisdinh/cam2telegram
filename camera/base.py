"""
Base camera configuration and abstract class.
"""
from dataclasses import dataclass, field


@dataclass
class CameraConfig:
    """Cấu hình cho mỗi camera."""

    name: str
    type: str  # "imou" hoặc "yoosee"
    rtsp_url: str
    rtsp_url_sub: str = ""  # URL phụ (độ phân giải thấp) cho motion detection

    def __post_init__(self) -> None:
        """Validate cấu hình."""
        if not self.name:
            raise ValueError("Camera name không được để trống")
        if not self.rtsp_url:
            raise ValueError(f"Camera '{self.name}': rtsp_url không được để trống")
        if self.type not in ("imou", "yoosee"):
            raise ValueError(
                f"Camera '{self.name}': type phải là 'imou' hoặc 'yoosee', "
                f"nhận được '{self.type}'"
            )
        # Nếu không có URL phụ, dùng URL chính cho motion detection
        if not self.rtsp_url_sub:
            self.rtsp_url_sub = self.rtsp_url

    @classmethod
    def from_dict(cls, data: dict) -> "CameraConfig":
        """Tạo CameraConfig từ dictionary (YAML config)."""
        return cls(
            name=data.get("name", "Unknown Camera"),
            type=data.get("type", "imou"),
            rtsp_url=data.get("rtsp_url", ""),
            rtsp_url_sub=data.get("rtsp_url_sub", ""),
        )
