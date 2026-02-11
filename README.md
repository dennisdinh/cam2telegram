# 📹 Camera to Telegram

Giải pháp tự động đẩy dữ liệu camera **Imou** và **Yoosee** lên **Telegram** để lưu trữ miễn phí, không giới hạn dung lượng.

## ✨ Tính năng

- 📸 **Chụp snapshot định kỳ** (mặc định mỗi 5 phút)
- 📹 **Ghi clip theo lịch** (mặc định mỗi 15 phút, clip 60 giây)
- 🚨 **Phát hiện chuyển động** → tự động ghi và upload
- 📤 **Upload lên Telegram** qua MTProto (hỗ trợ file tới 2GB)
- 🗑️ **Auto cleanup** file tạm sau khi upload
- 🔄 **Auto reconnect** khi mất kết nối camera
- 📱 **Thông báo realtime** khi phát hiện chuyển động

## 📋 Yêu cầu

- Python 3.10+
- FFmpeg
- Camera Imou hoặc Yoosee (đã bật RTSP)
- Tài khoản Telegram + API credentials

## 🚀 Hướng dẫn cài đặt

### 1. Cài FFmpeg

```bash
# macOS
brew install ffmpeg

# Ubuntu/Debian
sudo apt update && sudo apt install ffmpeg

# Windows: tải từ https://ffmpeg.org/download.html
```

### 2. Cài đặt project

```bash
cd cam2telegram
python3 -m venv venv
source venv/bin/activate    # macOS/Linux
# venv\Scripts\activate     # Windows

pip install -r requirements.txt
```

### 3. Lấy Telegram API credentials

1. Truy cập [my.telegram.org](https://my.telegram.org)
2. Đăng nhập bằng số điện thoại
3. Chọn **"API development tools"**
4. Tạo application mới → ghi lại `api_id` và `api_hash`

### 4. Tạo Telegram channel/group

1. Tạo **channel riêng tư** hoặc **group** trên Telegram
2. Lấy **Chat ID**:
   - Cách 1: Forward tin nhắn từ channel/group sang bot `@userinfobot`
   - Cách 2: Dùng bot `@RawDataBot`
   - Chat ID của channel bắt đầu bằng `-100`

### 5. Tìm RTSP URL camera

#### Camera Imou:
1. Mở app **Imou Life** → chọn camera → ⚙️ Settings
2. Bật **ONVIF** (nếu có)
3. RTSP URL thường là:
   ```
   # Main stream (độ phân giải cao)
   rtsp://admin:password@IP:554/cam/realmonitor?channel=1&subtype=0
   
   # Sub stream (độ phân giải thấp)
   rtsp://admin:password@IP:554/cam/realmonitor?channel=1&subtype=1
   ```

#### Camera Yoosee:
1. Mở app **Yoosee** → chọn camera → Settings
2. Bật **RTSP** → đặt mật khẩu RTSP
3. RTSP URL:
   ```
   # Main stream
   rtsp://admin:password@IP:554/onvif1
   
   # Sub stream
   rtsp://admin:password@IP:554/onvif2
   ```

> **Tip:** Kiểm tra RTSP bằng VLC: Mở VLC → Media → Open Network Stream → dán RTSP URL

### 6. Cấu hình

Mở `config.yaml` và điền thông tin:

```yaml
telegram:
  api_id: "12345678"
  api_hash: "abcdef1234567890"
  chat_id: -1001234567890

cameras:
  - name: "Imou - Phòng khách"
    type: imou
    rtsp_url: "rtsp://admin:pass@192.168.1.100:554/cam/realmonitor?channel=1&subtype=0"
    rtsp_url_sub: "rtsp://admin:pass@192.168.1.100:554/cam/realmonitor?channel=1&subtype=1"

  - name: "Yoosee - Cửa trước"
    type: yoosee
    rtsp_url: "rtsp://admin:pass@192.168.1.101:554/onvif1"
    rtsp_url_sub: "rtsp://admin:pass@192.168.1.101:554/onvif2"
```

### 7. Chạy

```bash
# Kiểm tra kết nối camera
python main.py --test-connection

# Chụp snapshot test
python main.py --test-snapshot

# Upload test lên Telegram (lần đầu cần nhập SĐT + OTP)
python main.py --test-upload

# Chạy chính thức
python main.py
```

> ⚠️ **Lần đầu chạy** Pyrogram sẽ yêu cầu nhập số điện thoại và mã OTP.
> Session được lưu tự động, lần sau không cần nhập lại.

## 🖥️ Chạy trên Raspberry Pi / VPS

### Systemd service (chạy nền, tự khởi động)

Tạo file `/etc/systemd/system/cam2telegram.service`:

```ini
[Unit]
Description=Camera to Telegram
After=network.target

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi/cam2telegram
ExecStart=/home/pi/cam2telegram/venv/bin/python main.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable cam2telegram
sudo systemctl start cam2telegram

# Xem logs
sudo journalctl -u cam2telegram -f
```

## ⚙️ Cấu hình chi tiết

| Tham số | Mặc định | Mô tả |
|---------|----------|-------|
| `recording.clip_duration` | 60 | Thời lượng mỗi clip (giây) |
| `recording.snapshot_interval` | 300 | Khoảng cách giữa các snapshot (giây) |
| `recording.motion_detection` | true | Bật/tắt phát hiện chuyển động |
| `recording.motion_sensitivity` | 25 | Độ nhạy motion (1-100, thấp = nhạy) |
| `recording.schedule_recording` | true | Ghi clip theo lịch |
| `recording.schedule_interval` | 900 | Khoảng cách giữa các clip (giây) |
| `recording.motion_cooldown` | 30 | Chờ giữa 2 lần phát hiện motion (giây) |
| `storage.max_local_size_mb` | 500 | Giới hạn thư mục tạm (MB) |

## 🔧 Troubleshooting

| Vấn đề | Giải pháp |
|--------|-----------|
| RTSP timeout | Kiểm tra IP camera, firewall, cùng mạng LAN |
| FFmpeg not found | Cài đặt FFmpeg: `brew install ffmpeg` |
| Telegram flood wait | Giảm tần suất upload, tăng interval |
| Motion quá nhạy | Tăng `motion_sensitivity` (ví dụ: 40-50) |
| File quá lớn | Giảm `clip_duration` (ví dụ: 30s) |

## 📄 License

MIT License
