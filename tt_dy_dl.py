#!/usr/bin/env python3
"""
Matrix Media Toolkit - TT-DY-DL
Bộ tải video TikTok & Douyin siêu tốc không logo (No Watermark).
Tích hợp aria2c, nạp cookies trình duyệt và tải song song hàng loạt.
"""

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Any, Optional
import zipfile
import urllib.request
import shutil
import concurrent.futures
import threading
import time

# Cấu hình UTF-8 cho Windows để tránh lỗi UnicodeEncodeError khi in tiếng Việt
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except AttributeError:
        pass

import questionary
from questionary import Style
import yt_dlp

# Cấu hình phong cách giao diện questionary
CUSTOM_STYLE = Style(
    [
        ("qmark", "fg:cyan bold"),
        ("question", "fg:white bold"),
        ("answer", "fg:green bold"),
        ("pointer", "fg:cyan bold"),
        ("highlighted", "fg:cyan bold"),
        ("selected", "fg:green"),
        ("separator", "fg:gray"),
        ("instruction", "fg:gray"),
    ]
)

# Các hằng số cấu hình mặc định
DEFAULT_OUTPUT_DIR = "./downloads"
DEFAULT_SINGLE_TEMPLATE = "%(title)s.%(ext)s"
DEFAULT_PLAYLIST_TEMPLATE = "%(uploader)s - %(playlist)s/%(title)s.%(ext)s"

# Khóa luồng và danh sách theo dõi tiến trình
print_lock = threading.Lock()
active_downloads = {}
active_downloads_lock = threading.Lock()


def safe_print(*args, **kwargs):
    """Hàm in an toàn trong môi trường đa luồng."""
    with print_lock:
        print(*args, **kwargs)


def setup_binaries() -> None:
    """Kiểm tra và tự động cấu hình aria2c cho môi trường Windows nếu thiếu."""
    if shutil.which("aria2c"):
        return

    local_bin = Path(__file__).parent / "bin"
    local_bin.mkdir(exist_ok=True)
    
    aria2c_exe = local_bin / "aria2c.exe"
    if aria2c_exe.exists():
        os.environ["PATH"] = str(local_bin) + os.pathsep + os.environ["PATH"]
        return

    if sys.platform != "win32":
        safe_print("\n  [CẢNH BÁO] Không tìm thấy 'aria2c' trong hệ thống.")
        safe_print("  Để tối ưu tốc độ tải, hãy cài đặt aria2c thông qua brew hoặc apt.")
        return

    safe_print("\n" + "=" * 60)
    safe_print("  Tự động tải công cụ tăng tốc aria2c cho Windows...")
    safe_print("=" * 60)

    url = "https://github.com/aria2/aria2/releases/download/release-1.37.0/aria2-1.37.0-win-64bit-build1.zip"
    zip_path = local_bin / "aria2.zip"

    try:
        safe_print("  Đang tải file zip từ GitHub...")
        urllib.request.urlretrieve(url, zip_path)
        
        safe_print("  Đang giải nén aria2c.exe...")
        with zipfile.ZipFile(zip_path, 'r') as zip_ref:
            for member in zip_ref.namelist():
                if member.endswith("aria2c.exe"):
                    data = zip_ref.read(member)
                    aria2c_exe.write_bytes(data)
                    break
        
        if zip_path.exists():
            zip_path.unlink()
            
        safe_print("  Tải thành công aria2c!")
        os.environ["PATH"] = str(local_bin) + os.pathsep + os.environ["PATH"]
        safe_print("=" * 60 + "\n")
    except Exception as e:
        safe_print(f"  [LỖI] Không thể tải tự động aria2c: {e}")
        safe_print("  Chương trình sẽ tiếp tục chạy bằng trình tải mặc định của yt-dlp.")


def check_and_update_ytdlp() -> None:
    """Tự động kiểm tra và nâng cấp thư viện yt-dlp."""
    safe_print("  Đang kiểm tra và cập nhật thư viện yt-dlp bản mới nhất...")
    try:
        import subprocess
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True
        )
        safe_print("  Cập nhật hoàn tất!")
    except Exception as e:
        safe_print(f"  Bỏ qua cập nhật tự động (hoặc thiếu quyền/không có mạng): {e}")


class DownloadConfig:
    """Cấu hình cho trình tải video TikTok & Douyin."""

    def __init__(self):
        self.url: str = ""
        self.is_playlist: bool = False
        self.output_dir: str = DEFAULT_OUTPUT_DIR
        self.format: str = "best"  # TikTok/Douyin thường chỉ có 1 file gốc duy nhất
        self.naming_template: str = DEFAULT_SINGLE_TEMPLATE
        self.audio_only: bool = False
        self.embed_thumbnail: bool = False
        self.add_metadata: bool = True
        self.proxy: Optional[str] = None
        self.geo_bypass: bool = True
        
        self.cookies: Optional[str] = None
        self.cookies_from_browser: Optional[str] = None
        
        # Cấu hình hiệu năng
        self.use_aria2c: bool = True
        self.max_connections: int = 16
        self.concurrent_downloads: int = 3

    def get_output_template(self) -> str:
        return str(Path(self.output_dir) / self.naming_template)

    def to_yt_dlp_opts(self) -> dict[str, Any]:
        opts = {
            "format": self.format,
            "outtmpl": self.get_output_template(),
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
            "ignoreerrors": True,
            "no_warnings": False,
            "quiet": True,
            "nokeepalive": False,
        }

        # Thiết lập nâng cao để vượt tường lửa TikTok/Douyin
        opts["socket_timeout"] = 30
        opts["retries"] = 10
        opts["http_headers"] = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "*/*",
            "Accept-Language": "vi-VN,vi;q=0.9,fr-FR;q=0.8,fr;q=0.7,en-US;q=0.6,en;q=0.5",
        }

        # Sử dụng aria2c tăng tốc kết nối tải
        if self.use_aria2c and shutil.which("aria2c"):
            opts["external_downloader"] = "aria2c"
            opts["external_downloader_args"] = {
                "default": [
                    f"--max-connection-per-server={self.max_connections}",
                    f"--split={self.max_connections}",
                    "--min-split-size=1M",
                    "--summary-interval=1"
                ]
            }

        postprocessors = []

        if self.audio_only:
            opts["format"] = "bestaudio/best"
            postprocessors.append(
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "320",
                }
            )

        if self.embed_thumbnail:
            opts["writethumbnail"] = True
            postprocessors.append({"key": "EmbedThumbnail"})

        if self.add_metadata:
            postprocessors.append({"key": "FFmpegMetadata"})

        if self.proxy:
            opts["proxy"] = self.proxy

        if self.geo_bypass:
            opts["geo_bypass"] = True

        if self.cookies:
            opts["cookiefile"] = self.cookies

        if self.cookies_from_browser:
            opts["cookiesfrombrowser"] = (self.cookies_from_browser,)

        if postprocessors:
            opts["postprocessors"] = postprocessors

        return opts


def progress_hook(d: dict[str, Any]) -> None:
    video_id = d.get("info_dict", {}).get("id") or "Unknown"
    title = d.get("info_dict", {}).get("title") or "Unknown Video"
    
    display_title = title[:30] + "..." if len(title) > 33 else title

    if d["status"] == "downloading":
        percent = d.get("_percent_str", "").strip()
        if not percent or percent == "N/A" or "%" not in percent:
            downloaded = d.get("downloaded_bytes", 0)
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total > 0:
                percent = f"{(downloaded / total) * 100:.1f}%"
            else:
                percent = "0.0%"
        else:
            percent = percent.strip()

        speed = d.get("_speed_str", "N/A").strip()
        eta = d.get("_eta_str", "N/A").strip()
        
        with active_downloads_lock:
            is_multi = len(active_downloads) > 1
            active_downloads[video_id] = percent
            
        if is_multi:
            try:
                pct_val = float(percent.replace("%", "").strip())
            except ValueError:
                pct_val = 0.0
                
            last_pct_attr = f"_last_pct_{video_id}"
            last_printed = getattr(progress_hook, last_pct_attr, -5.0)
            
            if pct_val - last_printed >= 5.0 or pct_val >= 99.9:
                setattr(progress_hook, last_pct_attr, pct_val)
                safe_print(f"  [Tải song song] {display_title}: {percent} | Tốc độ: {speed} | Còn lại: {eta}")
        else:
            filename = d.get("filename", "Unknown")
            display_name = Path(filename).name
            if len(display_name) > 40:
                display_name = display_name[:37] + "..."
            with print_lock:
                print(
                    f"\r  Đang tải: {percent} | Tốc độ: {speed} | Còn lại: {eta} | {display_name}",
                    end="",
                    flush=True,
                )

    elif d["status"] == "finished":
        with active_downloads_lock:
            active_downloads.pop(video_id, None)
        safe_print(f"\n  [Hoàn thành] Đã tải xong: {title}")

    elif d["status"] == "error":
        with active_downloads_lock:
            active_downloads.pop(video_id, None)
        safe_print(f"\n  [LỖI] Xảy ra sự cố khi tải video: {title}")


def postprocessor_hook(d: dict[str, Any]) -> None:
    if d["status"] == "started":
        pp_name = d.get("postprocessor", "Unknown")
        safe_print(f"  [Hậu kỳ] Đang thực hiện xử lý: {pp_name}...")
    elif d["status"] == "finished":
        safe_print(f"  [Hậu kỳ] Hoàn thành xử lý hậu kỳ.")


def validate_tt_dy_url(url: str) -> bool:
    """Kiểm tra xem URL có phải là TikTok hoặc Douyin hợp lệ không."""
    patterns = [
        r"^https?://(www\.)?tiktok\.com/",
        r"^https?://vt\.tiktok\.com/",
        r"^https?://(www\.)?douyin\.com/",
        r"^https?://v\.douyin\.com/",
        r"^https?://(www\.)?iesdouyin\.com/",
    ]
    for pattern in patterns:
        if re.match(pattern, url, re.IGNORECASE):
            return True
    return False


def is_txt_file(path_str: str) -> bool:
    try:
        path = Path(path_str)
        return path.exists() and path.is_file() and path.suffix.lower() == ".txt"
    except Exception:
        return False


def detect_playlist(url: str, cookies_from_browser: Optional[str] = None, cookiefile: Optional[str] = None) -> tuple[bool, Optional[dict]]:
    """Phân tích URL xem là trang cá nhân (danh sách video) hay video đơn lẻ."""
    safe_print("\n  Đang phân tích URL TikTok/Douyin...")

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
        "http_headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
    }
    if cookies_from_browser:
        ydl_opts["cookiesfrombrowser"] = (cookies_from_browser,)
    if cookiefile:
        ydl_opts["cookiefile"] = cookiefile

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)

            if info is None:
                return False, None

            is_playlist = info.get("_type") == "playlist" or "entries" in info

            if is_playlist:
                entry_count = len(info.get("entries", []))
                playlist_title = info.get("title", "Kênh người dùng")
                safe_print(
                    f"  Phát hiện: Danh sách/Kênh - '{playlist_title}' ({entry_count} videos)"
                )
            else:
                video_title = info.get("title", "Video đơn lẻ")
                safe_print(f"  Phát hiện: Video đơn lẻ - '{video_title}'")

            return is_playlist, info

    except yt_dlp.utils.DownloadError as e:
        safe_print(f"  Lỗi phân tích URL: {e}")
        return False, None


def execute_download_core(config: DownloadConfig) -> bool:
    output_dir = Path(config.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        opts = config.to_yt_dlp_opts()
        opts["ignoreerrors"] = False
        with yt_dlp.YoutubeDL(opts) as ydl:
            exit_code = ydl.download([config.url])
            return exit_code == 0
    except yt_dlp.utils.DownloadError as e:
        safe_print(f"  [LỖI TẢI XUỐNG] {e}")
        return False
    except Exception as e:
        safe_print(f"  [LỖI HỆ THỐNG] {e}")
        return False


def execute_download(config: DownloadConfig, urls_list: list[str] = None) -> bool:
    if urls_list and len(urls_list) > 1:
        download_multiple_urls(urls_list, config)
        return True
    else:
        if urls_list:
            config.url = urls_list[0]
            config.is_playlist = False
            config.naming_template = DEFAULT_SINGLE_TEMPLATE
            
        print(f"\n{'='*60}")
        print("  Bắt đầu tải xuống TikTok/Douyin")
        print(f"{'='*60}")
        print(f"  URL: {config.url}")
        print(f"  Thư mục lưu: {config.output_dir}")
        print(f"  Loại tải: {'Chỉ trích xuất MP3 (320kbps)' if config.audio_only else 'Tải Video gốc không logo (MP4)'}")
        print(f"  Bộ tăng tốc aria2c: {'KÍCH HOẠT' if config.use_aria2c and shutil.which('aria2c') else 'Không dùng'}")
        
        options_list = []
        if config.embed_thumbnail:
            options_list.append("Nhúng Thumbnail")
        if config.add_metadata:
            options_list.append("Ghi Metadata")
        if config.proxy:
            options_list.append(f"Proxy: {config.proxy}")

        if options_list:
            print(f"  Tùy chọn phụ: {', '.join(options_list)}")

        print(f"{'='*60}\n")

        start_time = time.time()
        try:
            success = execute_download_core(config)
            duration = time.time() - start_time
            if success:
                print(f"\n{'='*60}")
                print(f"  Tải hoàn tất thành công! (Thời gian: {duration:.1f} giây)")
                print(f"{'='*60}\n")
            return success
        except KeyboardInterrupt:
            print("\n\n  Hủy tải xuống bởi người dùng.")
            return False
        except Exception as e:
            print(f"\n  Lỗi hệ thống: {e}")
            return False


def download_multiple_urls(urls: list[str], base_config: DownloadConfig) -> None:
    total_urls = len(urls)
    safe_print(f"\n{'='*60}")
    safe_print(f"  Bắt đầu tải song song hàng loạt ({total_urls} videos)")
    safe_print(f"  Số luồng tối đa hoạt động: {base_config.concurrent_downloads}")
    safe_print(f"  Tăng tốc aria2c: {'Có' if base_config.use_aria2c and shutil.which('aria2c') else 'Không'}")
    safe_print(f"{'='*60}\n")

    with active_downloads_lock:
        for idx, url in enumerate(urls):
            active_downloads[f"init_{idx}"] = "0.0%"

    def worker(url: str, index: int):
        config = DownloadConfig()
        config.url = url
        config.is_playlist = False
        config.output_dir = base_config.output_dir
        config.format = base_config.format
        config.naming_template = base_config.naming_template
        config.audio_only = base_config.audio_only
        config.embed_thumbnail = base_config.embed_thumbnail
        config.add_metadata = base_config.add_metadata
        config.proxy = base_config.proxy
        config.geo_bypass = base_config.geo_bypass
        config.use_aria2c = base_config.use_aria2c
        config.max_connections = base_config.max_connections
        config.cookies = base_config.cookies
        config.cookies_from_browser = base_config.cookies_from_browser
        
        if base_config.is_playlist:
            config.naming_template = base_config.naming_template.replace("%(playlist_index)03d", f"{index:03d}")
        
        with active_downloads_lock:
            active_downloads.pop(f"init_{index-1}", None)

        try:
            success = execute_download_core(config)
            return success
        except Exception as e:
            safe_print(f"  [LỖI] Luồng {index} gặp sự cố: {e}")
            return False

    start_time = time.time()
    success_count = 0
    
    with concurrent.futures.ThreadPoolExecutor(max_workers=base_config.concurrent_downloads) as executor:
        futures = {executor.submit(worker, url, idx + 1): url for idx, url in enumerate(urls)}
        for future in concurrent.futures.as_completed(futures):
            url = futures[future]
            try:
                success = future.result()
                if success:
                    success_count += 1
            except Exception as e:
                safe_print(f"  [LỖI LUỒNG] Lỗi ngoại lệ xảy ra trên link {url}: {e}")

    with active_downloads_lock:
        active_downloads.clear()

    end_time = time.time()
    duration = end_time - start_time
    
    safe_print(f"\n{'='*60}")
    safe_print(f"  Hoàn tất tiến trình tải hàng loạt!")
    safe_print(f"  Thành công: {success_count}/{total_urls} video(s)")
    safe_print(f"  Tổng thời gian tải: {duration:.1f} giây")
    safe_print(f"{'='*60}\n")


def show_advanced_menu(config: DownloadConfig) -> Optional[DownloadConfig]:
    while True:
        print("\n")
        choice = questionary.select(
            "Cấu hình tải xuống nâng cao:",
            choices=[
                "1. Chọn định dạng (Video gốc hoặc Chỉ tải MP3)",
                "2. Cấu hình thư mục lưu & Mẫu đặt tên",
                "3. Tùy chọn Tăng tốc & Đa luồng",
                "4. Bắt đầu tải xuống",
                "← Quay lại Menu chính",
            ],
            style=CUSTOM_STYLE,
        ).ask()

        if choice is None or choice == "← Quay lại Menu chính":
            return None

        if "1. Chọn định dạng" in choice:
            config.audio_only = questionary.confirm(
                "Bạn chỉ muốn tải nhạc MP3 chất lượng cao (320kbps)?",
                default=config.audio_only,
                style=CUSTOM_STYLE
            ).ask()
            if config.audio_only:
                print("  Đã cấu hình: Chỉ tải âm thanh MP3.")
            else:
                print("  Đã cấu hình: Tải video gốc (không logo).")

        elif "2. Cấu hình thư mục" in choice:
            new_dir = questionary.text(
                "Nhập đường dẫn thư mục lưu:", default=config.output_dir, style=CUSTOM_STYLE
            ).ask()
            if new_dir:
                config.output_dir = new_dir
                
            custom_name = questionary.text(
                "Nhập mẫu đặt tên tùy chỉnh (để trống nếu dùng mặc định):",
                default=config.naming_template,
                style=CUSTOM_STYLE
            ).ask()
            if custom_name:
                config.naming_template = custom_name

        elif "3. Tùy chọn Tăng tốc" in choice:
            config.use_aria2c = questionary.confirm(
                "Sử dụng công cụ tải siêu tốc aria2c?", default=config.use_aria2c, style=CUSTOM_STYLE
            ).ask()
            if config.use_aria2c:
                conn = questionary.text(
                    "Số lượng kết nối song song trên mỗi video (Mặc định: 16):", 
                    default=str(config.max_connections),
                    style=CUSTOM_STYLE
                ).ask()
                try:
                    config.max_connections = max(1, min(16, int(conn)))
                except ValueError:
                    pass

            concurrent = questionary.text(
                "Số lượng video tải song song cùng lúc (Khi tải hàng loạt):",
                default=str(config.concurrent_downloads),
                style=CUSTOM_STYLE
            ).ask()
            try:
                config.concurrent_downloads = max(1, int(concurrent))
            except ValueError:
                pass

        elif "4. Bắt đầu tải" in choice:
            return config


def show_main_menu(config: DownloadConfig) -> Optional[str]:
    print("\n")
    return questionary.select(
        "Chọn chế độ tải xuống của bạn:",
        choices=[
            "1. Tải nhanh theo cấu hình mặc định (Khuyên dùng)",
            "2. Cấu hình nâng cao & Tải xuống",
            "3. Thoát chương trình",
        ],
        style=CUSTOM_STYLE,
    ).ask()


def main():
    parser = argparse.ArgumentParser(
        description="Matrix Media Toolkit - TT-DY-DL - Trình tải TikTok & Douyin siêu tốc không logo",
    )
    parser.add_argument("url", help="Đường dẫn URL video/kênh hoặc đường dẫn tới file chứa danh sách link .txt")
    parser.add_argument("-v", "--version", action="version", version="tt-dy-dl 1.0.0")
    parser.add_argument("--non-interactive", "-y", action="store_true", help="Chạy không tương tác")
    parser.add_argument("--output", "-o", help="Thư mục lưu video")
    parser.add_argument("--audio", "-a", action="store_true", help="Chỉ trích xuất âm thanh (MP3)")
    parser.add_argument("--connections", "-c", type=int, default=16, help="Số lượng kết nối tối đa cho aria2c")
    parser.add_argument("--concurrent", "-p", type=int, default=3, help="Số video tải song song cùng lúc")
    parser.add_argument("--cookies-from-browser", "-b", help="Đọc cookies từ trình duyệt (chrome, firefox, edge, vv)")
    parser.add_argument("--cookies", "-k", help="Đường dẫn đến file cookies.txt")

    args = parser.parse_args()

    print("\n" + "=" * 60)
    print("  Matrix Media Toolkit - TT-DY-DL - Bộ Tải TikTok & Douyin Không Logo")
    print("  Tích Hợp: aria2c (Tăng tốc tải) & Trích xuất MP3")
    print("=" * 60)

    # Khởi tạo công cụ phụ trợ
    check_and_update_ytdlp()
    setup_binaries()

    if not shutil.which("ffmpeg"):
        print("\n  [CẢNH BÁO] Không tìm thấy 'ffmpeg' trong hệ thống.")
        print("  Tính năng trích xuất nhạc MP3 có thể không hoạt động ổn định.")

    config = DownloadConfig()
    config.cookies_from_browser = args.cookies_from_browser
    config.cookies = args.cookies
    urls_list = []
    
    if is_txt_file(args.url):
        config.is_playlist = True
        try:
            with open(args.url, "r", encoding="utf-8") as f:
                for line in f:
                    line_url = line.strip()
                    if line_url and not line_url.startswith("#"):
                        urls_list.append(line_url)
            print(f"\n  [Tải danh sách] Đã nạp thành công {len(urls_list)} link từ file: {args.url}")
        except Exception as e:
            print(f"\n  [LỖI] Không thể đọc tệp tin danh sách: {e}")
            sys.exit(1)
    else:
        config.url = args.url
        is_playlist, info = detect_playlist(args.url, cookies_from_browser=args.cookies_from_browser, cookiefile=args.cookies)
        config.is_playlist = is_playlist
        
        if info is None:
            print("\n  [LỖI] Không thể phân tích URL này. Vui lòng kiểm tra lại kết nối mạng hoặc link.")
            sys.exit(1)
            
        if is_playlist and info and "entries" in info:
            for entry in info["entries"]:
                if entry:
                    entry_url = entry.get("url")
                    if entry_url:
                        urls_list.append(entry_url)

    if config.is_playlist:
        config.naming_template = DEFAULT_PLAYLIST_TEMPLATE
    else:
        config.naming_template = DEFAULT_SINGLE_TEMPLATE

    is_interactive = sys.stdin.isatty() and not args.non_interactive

    if not is_interactive:
        print("\n  [Headless] Đang chạy chế độ tự động...")
        if args.output:
            config.output_dir = args.output
        if args.audio:
            config.audio_only = True
        if args.connections:
            config.max_connections = max(1, min(16, args.connections))
        if args.concurrent:
            config.concurrent_downloads = max(1, args.concurrent)

        execute_download(config, urls_list)
        sys.exit(0)

    # Vòng lặp menu chính
    while True:
        choice = show_main_menu(config)

        if choice is None or "Thoát chương trình" in choice:
            print("\n  Tạm biệt!\n")
            sys.exit(0)

        elif "Tải nhanh" in choice:
            execute_download(config, urls_list)
            
            again = questionary.confirm(
                "Bạn có muốn tải tiếp video/danh sách khác không?", default=False, style=CUSTOM_STYLE
            ).ask()

            if not again:
                print("\n  Tạm biệt!\n")
                sys.exit(0)
            else:
                new_url = questionary.text(
                    "Nhập đường dẫn URL hoặc file .txt mới:", style=CUSTOM_STYLE
                ).ask()

                if new_url:
                    args.url = new_url
                    config = DownloadConfig()
                    urls_list = []
                    
                    if is_txt_file(new_url):
                        config.is_playlist = True
                        with open(new_url, "r", encoding="utf-8") as f:
                            for line in f:
                                line_url = line.strip()
                                if line_url and not line_url.startswith("#"):
                                        urls_list.append(line_url)
                    else:
                        config.url = new_url
                        is_playlist, info = detect_playlist(new_url, cookies_from_browser=config.cookies_from_browser, cookiefile=config.cookies)
                        config.is_playlist = is_playlist
                        
                        if info is None:
                            print("\n  [LỖI] Không thể phân tích URL này.")
                            continue
                            
                        if is_playlist:
                            config.naming_template = DEFAULT_PLAYLIST_TEMPLATE
                            if info and "entries" in info:
                                for entry in info["entries"]:
                                    if entry:
                                        entry_url = entry.get("url")
                                        if entry_url:
                                            urls_list.append(entry_url)
                        else:
                            config.naming_template = DEFAULT_SINGLE_TEMPLATE

        elif "Cấu hình nâng cao" in choice:
            updated_config = show_advanced_menu(config)
            if updated_config:
                config = updated_config
                execute_download(config, urls_list)
                
                again = questionary.confirm(
                    "Bạn có muốn tải tiếp video/danh sách khác không?", default=False, style=CUSTOM_STYLE
                ).ask()
                
                if not again:
                    print("\n  Tạm biệt!\n")
                    sys.exit(0)
                else:
                    new_url = questionary.text(
                        "Nhập đường dẫn URL hoặc file .txt mới:", style=CUSTOM_STYLE
                    ).ask()
                    # (Khôi phục luồng tải tương tự như trên)
                    if new_url:
                        args.url = new_url
                        config = DownloadConfig()
                        urls_list = []
                        if is_txt_file(new_url):
                            config.is_playlist = True
                            with open(new_url, "r", encoding="utf-8") as f:
                                for line in f:
                                    line_url = line.strip()
                                    if line_url and not line_url.startswith("#"):
                                        urls_list.append(line_url)
                        else:
                            config.url = new_url
                            is_playlist, info = detect_playlist(new_url, cookies_from_browser=config.cookies_from_browser, cookiefile=config.cookies)
                            config.is_playlist = is_playlist
                            if info is None:
                                print("\n  [LỖI] Không thể phân tích URL này.")
                                continue
                            if is_playlist:
                                config.naming_template = DEFAULT_PLAYLIST_TEMPLATE
                                if info and "entries" in info:
                                    for entry in info["entries"]:
                                        if entry:
                                            entry_url = entry.get("url")
                                            if entry_url:
                                                urls_list.append(entry_url)
                            else:
                                config.naming_template = DEFAULT_SINGLE_TEMPLATE


if __name__ == "__main__":
    main()
