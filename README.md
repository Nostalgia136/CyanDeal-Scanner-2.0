# CyanDeal Scanner 2.0 — desktop prototype

## Chức năng hiện có

- Giao diện Windows tiếng Việt: cấu hình Telegram, TinyFish, từ khóa Lazada, chu kỳ quét, ngưỡng cảnh báo, bắt đầu/dừng và nhật ký.
- Chế độ quét Lazada trực tiếp qua TinyFish Agent API khi có API key; hỗ trợ Profile ID đã lưu.
- Quét luân phiên 8 nhóm Công nghệ – Điện tử; mỗi lượt lấy tối đa 5 sản phẩm để kiểm tra chi tiết.
- Tách lịch sử giá theo từng SKU khi Lazada hiển thị mã phân loại; lưu tên phân loại, ảnh và URL SKU nếu trang cung cấp link có thể xác minh.
- Gửi ảnh sản phẩm kèm cảnh báo Telegram khi ảnh công khai có thể tải được; tự chuyển sang tin nhắn chữ nếu gửi ảnh thất bại.
- Chế độ đọc feed CSV/JSON cục bộ khi không cấu hình TinyFish.
- Phân tích lịch sử giá bằng SQLite. Ba lần quan sát đầu tạo baseline; các lần sau so với median tối đa 10 quan sát trước.
- Mặc định cảnh báo giảm sâu từ 60%; nghi vấn lỗi giá từ 80% so với median. Đây là heuristic, không phải bằng chứng chắc chắn về lỗi giá.
- Chống gửi lặp theo thời gian cooldown, giới hạn số cảnh báo mỗi lượt và gửi Telegram.
- Nhập kết quả TinyFish JSON đã lưu thành feed CSV/JSON.
- Phân tích chẩn đoán trang bị chặn/CAPTCHA; không có chức năng vượt CAPTCHA.

## Theo dõi kênh Telegram công khai

- Khi bấm **BẮT ĐẦU QUÉT**, ứng dụng đồng thời theo dõi trang công khai `https://t.me/s/cuongtruewireless` theo chu kỳ quét hiện tại.
- Lần chạy đầu chỉ ghi nhận mã bài mới nhất làm mốc, không gửi lại bài cũ.
- Các lượt sau chỉ chuyển bài mới có một trong các cụm từ: `lỗi giá`, `giá lỗi`, `bug giá`, `giá sập`, `giá ảo`.
- Tin được gửi tới Chat ID Telegram đang cấu hình. Ưu tiên ảnh có sẵn trong bài Telegram; nếu không có, thử đọc ảnh xem trước `og:image` từ trang sản phẩm ở các sàn được hỗ trợ. Nếu không lấy được ảnh, gửi nội dung dạng chữ.
- Tin nhắn có phân loại sản phẩm theo từ khóa (tai nghe, điện thoại, laptop/máy tính, máy tính bảng, đồng hồ, loa/âm thanh, phụ kiện, gia dụng, gaming; không nhận diện được thì ghi `Khác`). Đây là phân loại tự động theo chữ trong bài và URL, không phải AI xác minh.
- Các link sản phẩm tìm thấy trong bài được đính kèm trong tin nhắn; link đầu tiên hợp lệ có thêm nút **MUA NGAY**. Link bài đăng gốc vẫn được giữ lại.
- Mã bài đã xử lý được lưu trong `channel_watch_state.json` trong thư mục dữ liệu người dùng để chống gửi trùng và tiếp tục sau khi đóng ứng dụng.
- Đây là polling trang xem trước công khai, không phải Telegram Bot API và không cần quyền admin của kênh. Cơ chế phụ thuộc trang công khai Telegram; nếu Telegram thay đổi cấu trúc hoặc giới hạn truy cập, nhật ký sẽ báo lỗi và không tự đánh dấu bài chưa gửi là đã xử lý.
- Chỉ chạy khi ứng dụng đang mở và chế độ theo dõi đang bật; không có dịch vụ nền khi đóng EXE.

## Những gì chưa hoàn thiện

- Chỉ luồng Lazada trực tiếp qua TinyFish được tích hợp. Shopee chưa có collector tự động ổn định.
- Quét danh mục theo vòng luân phiên, không phải toàn bộ danh sách sản phẩm của Lazada trong một lượt. Mỗi lượt chỉ kiểm tra tối đa 5 trang sản phẩm thuộc một nhóm; muốn phủ rộng hơn cần nhiều lượt và có thể tốn TinyFish credits.
- Việc đọc đủ mọi biến thể phụ thuộc dữ liệu hiển thị trên trang chi tiết. Nếu TinyFish không lấy được SKU/giá/ảnh, ứng dụng giữ mức sản phẩm chung và ghi rõ chưa xác minh.
- Link mua chỉ được đánh dấu đúng SKU khi URL trả về có SKU ID khớp; nếu không, nút mua mở trang sản phẩm chung và tin nhắn ghi chú rõ điều đó.
- Giá trên trang tìm kiếm có thể khác trang chi tiết/giá cuối cùng; cần xác minh trước khi mua.
- Chưa build hoặc kiểm thử EXE trên Windows trong môi trường phát triển hiện tại.
- Chưa kiểm thử bằng API key TinyFish thật của người dùng. Các bài test API dùng mock; nút kiểm tra API trên máy Windows sẽ tạo một lượt automation thật và có thể tiêu tốn quota/credits.
- Chưa có kiểm thử đầu-cuối hoàn chỉnh từ quét marketplace tới tin nhắn Telegram thật.

## Cài đặt và chạy trên Windows

1. Cài Python 3.11 trở lên.
2. Giải nén toàn bộ thư mục dự án.
3. Nhấp đúp `build_windows.bat`.
4. Nếu build thành công, chạy `dist\CyanDealScanner.exe`.
5. Nhập Bot Token, Chat ID và TinyFish API key ngay trong ứng dụng; không gửi các khóa này qua chat.
6. Bấm nút kiểm tra Telegram và kiểm tra API TinyFish trước khi bật theo dõi.

`build_windows.bat` tạo môi trường ảo, cài PyInstaller, chạy unit tests, kiểm tra cú pháp và đóng gói. Việc build thành công chưa thay thế kiểm thử mở EXE trên một máy Windows thật.

## Bảo mật

TinyFish API key và Telegram Bot Token được lưu bằng Windows DPAPI trong `%LOCALAPPDATA%\CyanDealScanner\` dưới dạng các file `.dpapi`. `config.json` không ghi hai bí mật này ở dạng chữ thường. DPAPI gắn với tài khoản Windows đã mã hóa; chuyển file sang máy/tài khoản khác không bảo đảm giải mã được.

Nếu nâng cấp từ bản cũ có lưu khóa dạng chữ thường trong `config.json`, ứng dụng thử chuyển sang DPAPI khi khởi động. Sau khi xác nhận bản mới hoạt động, nên xóa các bản sao lưu cấu hình cũ có chứa khóa. Nếu khóa từng bị chia sẻ hoặc lộ, hãy thu hồi và tạo khóa mới.

ChatGPT TinyFish plugin đã kết nối không tự cấp API key REST cho ứng dụng Windows; API key và quota của TinyFish API được quản lý riêng.

## Cấu hình và dữ liệu

Ứng dụng lưu cấu hình, lịch sử giá, log và feed TinyFish đã tạo trong `%LOCALAPPDATA%\CyanDealScanner`, không ghi vào thư mục cài EXE. Điều này hỗ trợ chạy từ Downloads hoặc Program Files mà không cần quyền ghi vào thư mục cài đặt.

## Feed cục bộ

CSV cần các cột: `marketplace,product_id,title,url,price`; marketplace là `shopee` hoặc `lazada`.

JSON dùng object có các mảng `shopee` và/hoặc `lazada`. Xem `sample_feed.json` và `sample_feed.csv`. `sample_feed_demo.csv` chỉ chứa dữ liệu giả để thử giao diện, không phải deal thật.

## Kiểm thử cho người phát triển

```bash
python -m unittest discover -s tests -v
python -m py_compile *.py
python main.py --feed sample_feed.json --once
```

Lệnh `main.py` hiện là runner cho feed cục bộ; luồng TinyFish trực tiếp được vận hành từ giao diện `desktop_app.py`.

## TinyFish API

- `POST /v1/automation/run` dùng cho nút kiểm tra kết nối, đọc một trang công khai.
- `POST /v1/automation/run-async` bắt đầu lượt tìm kiếm Lazada.
- `GET /v1/runs/{run_id}` lấy trạng thái và kết quả.
- Gửi khóa qua header `X-API-Key`; có thể dùng Profile ID đã lưu để tái sử dụng phiên trình duyệt.
- Khi gặp CAPTCHA/xác minh/chặn, ứng dụng dừng và báo lỗi; không cố vượt qua.
- Nút kiểm tra API thực hiện một lượt automation thật và có thể tính quota/credits.


## Build EXE bằng GitHub Actions (không cần cài Python trên máy dùng)

Nếu anh có tài khoản GitHub, có thể build trên máy Windows của GitHub:

1. Tạo repository mới trên GitHub (để Private nếu mã nguồn là riêng tư).
2. Tải và giải nén ZIP mã nguồn này trên máy tính.
3. Đưa toàn bộ nội dung thư mục `CyanDeal-Scanner-2.0` lên repository, giữ nguyên thư mục `.github`.
4. Mở tab **Actions**, chọn **Build Windows EXE**, bấm **Run workflow**.
5. Chờ các bước test và build hoàn tất màu xanh.
6. Mở lần chạy vừa xong ở phần **Artifacts**, tải `CyanDealScanner-Windows-x64`.
7. Giải nén artifact để lấy `CyanDealScanner.exe`.

Workflow chạy trên `windows-latest`, kiểm thử trước khi build và chỉ đưa EXE lên artifact nếu file được tạo. Bé không thể tự chạy workflow trong tài khoản GitHub của anh khi chưa có repository/quyền truy cập. Artifact mặc định lưu 14 ngày. Đây là build CI; vẫn cần mở EXE trên máy Windows để kiểm tra GUI và kết nối thật.
