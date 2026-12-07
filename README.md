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

## Theo dõi nhiều kênh Telegram công khai

Khi bấm **BẮT ĐẦU QUÉT**, ứng dụng theo dõi độc lập các trang xem trước công khai của 7 kênh. Các trang được tải đồng thời; kênh phản hồi trước được xử lý trước. Chu kỳ kiểm tra mặc định khoảng 30 giây, không bị chờ lượt quét TinyFish/feed. Danh sách nguồn:

- `@cuongtruewireless`: deal công nghệ/phụ kiện và bài có dấu hiệu nghi vấn lỗi giá.
- `@ankervn`: phụ kiện Anker, sạc, cáp, pin dự phòng và thiết bị liên quan.
- `@congdongchoisacvn`: sạc, cáp, phụ kiện và các deal công nghệ.
- `@gocsandeal`: nguồn deal tổng hợp; chỉ chuyển bài thuộc nhóm công nghệ/phụ kiện được nhận diện.
- `@stevendealcongnghe`: deal điện thoại và công nghệ.
- `@hoisansalepc`: linh kiện PC và máy tính.
- `@sansalelinhkienpc1`: linh kiện PC, CPU/GPU và deal công nghệ.

Cơ chế lọc:
- Cả 7 nguồn đều được xét deal thông thường. Bài có cụm từ `lỗi giá`, `giá lỗi`, `bug giá`, `giá sập`, `giá ảo` được ưu tiên phân luồng vào nhóm Lỗi giá; deal thường gửi vào nhóm CyanDeal.
- Chuyển bài có dấu hiệu deal/giá và nhận diện được sản phẩm công nghệ/phụ kiện. Không bắt buộc link sản phẩm phải nằm trong phần chữ của bài; link trên nút/media cũng được thu thập nếu trang công khai cung cấp. Bài voucher chung không nêu sản phẩm công nghệ sẽ bị bỏ qua.
- Phân loại theo từ khóa minh bạch (tai nghe, điện thoại, laptop, máy tính bảng, đồng hồ, loa, linh kiện PC, sạc/phụ kiện, gaming, gia dụng điện tử). Đây không phải nhận diện AI; bài không rõ nhóm sẽ không được chuyển như deal thường.
- Mỗi kênh có mốc bài đọc riêng. Lần đầu bật theo dõi, ứng dụng chỉ ghi nhận bài mới nhất làm mốc; toàn bộ bài đã tồn tại trước thời điểm đó được bỏ qua, không gửi và không tính là deal/spam.
- Các lượt sau chỉ xử lý bài mới hơn mốc đã lưu. Chống trùng chéo giữa 7 kênh trong 24 giờ bằng link sản phẩm đã chuẩn hóa, giá và độ tương đồng nội dung; giữ tối đa 500 dấu nhận diện gần nhất.
- Ưu tiên ảnh có sẵn trong bài (CSS background, `img/src` hoặc `srcset`); nếu không có, thử lấy ảnh xem trước `og:image` từ link sản phẩm trên các sàn được hỗ trợ. Khi Telegram không tải được ảnh qua URL, ứng dụng thử tải ảnh về máy rồi upload trực tiếp lên Telegram. Nếu cả hai cách đều thất bại, gửi nội dung dạng chữ và ghi lý do trong chẩn đoán.
- Tin gửi kèm tên nguồn, link sản phẩm tìm thấy và link bài đăng gốc. Link sản phẩm đầu tiên hợp lệ có nút **MUA NGAY**.

Nút **Kiểm tra kênh ngay** đọc cả danh sách nguồn để báo kênh nào truy cập được, số bài đọc và số bài khớp; thao tác này không gửi tin nhắn và không thay đổi mốc bài đã đọc.

Đây là polling trang xem trước công khai, không phải Telegram push và không cần quyền admin của kênh. Ứng dụng kiểm tra khoảng 30 giây/lần khi đang mở và chế độ theo dõi bật; không có dịch vụ nền khi đóng EXE. Vì vậy đây là theo dõi gần realtime, độ trễ còn phụ thuộc khả năng truy cập từng trang.

Các deal được chuyển tiếp là nội dung do kênh nguồn đăng, **không có nghĩa CyanDeal đã xác minh giá cuối cùng hoặc tính khả dụng của voucher**. Anh vẫn cần mở link và kiểm tra biến thể, giá sau xu/voucher, phí vận chuyển và tài khoản trước khi mua.

`@BXTLab` hiện chưa có luồng bài đăng công khai đọc được bằng cơ chế preview này nên không nằm trong danh sách mặc định. Không dùng đăng nhập tài khoản Telegram cá nhân hay truy cập nhóm riêng tư để lấy bài.
 
## Tách riêng thông báo nghi vấn lỗi giá

- Có thể cấu hình một Chat ID Telegram riêng cho nhóm nghi vấn lỗi giá tại mục **Kết nối Telegram**.
- Thêm bot vào nhóm riêng, cấp quyền gửi tin nhắn và nhập Chat ID nhóm (thường có dạng `-100...`). Dùng nút **Lưu & thử nhóm lỗi giá** để kiểm tra kết nối.
- Bài có từ khóa nghi vấn lỗi giá được chuyển vào nhóm riêng; deal thông thường tiếp tục gửi vào Chat ID nhóm chính.
- Nếu để trống Chat ID nhóm lỗi giá, cảnh báo nghi vấn lỗi giá sẽ tiếp tục gửi vào nhóm chính để không bị mất tin.
- Việc phân loại hiện dựa trên các cụm từ như `lỗi giá`, `giá lỗi`, `bug giá`, `giá sập`, `giá ảo`; nhãn là dấu hiệu nhận biết từ nội dung kênh, không phải kết luận CyanDeal đã xác minh lỗi giá.

## Bảo vệ chi phí TinyFish

- Nếu API trả HTTP 402 hoặc thông báo ví/credits không đủ, ứng dụng khóa TinyFish ngay lập tức và không gửi thêm yêu cầu quét.
- Nếu 2 lượt TinyFish liên tiếp gặp lỗi, hoặc 3 lượt liên tiếp không tạo được sản phẩm dùng được, ứng dụng tự khóa TinyFish để tránh tiếp tục tiêu credits vào các lượt không hiệu quả.
- Trạng thái khóa được lưu tại `%LOCALAPPDATA%\\CyanDealScanner\\tinyfish_guard.json` và vẫn giữ sau khi đóng/mở lại ứng dụng.
- Khi TinyFish bị khóa, vòng lặp vẫn tiếp tục đọc các kênh Telegram công khai và gửi deal; không gọi TinyFish và không cần file feed sản phẩm.
- Chỉ mở khóa bằng nút **Mở khóa TinyFish (sau khi nạp tiền)** sau khi người dùng xác nhận đã xử lý nguyên nhân. Mở khóa không tự chạy; người dùng phải bấm BẮT ĐẦU QUÉT.
- Bộ bảo vệ không tự nạp tiền và không bật auto-reload. Việc giới hạn lỗi/rỗng không thay thế giới hạn chi phí ở phía nhà cung cấp; số tiền đã dùng trong một lượt TinyFish vẫn có thể bị tính phí trước khi ứng dụng nhận kết quả.

## Phân tích sản phẩm và voucher (đang phát triển)

- Giao diện Windows có ô dán link sản phẩm Shopee/Lazada để phân tích.
- Có thể gửi link cho bot Telegram khi CyanDeal đang chạy. Chat ID nhận link phải được chủ máy thêm vào danh sách cho phép; gửi `/start` cho bot để xem Chat ID. Bot không phân tích link từ cuộc trò chuyện chưa được cấp quyền.
- Lưu quan sát giá trong SQLite riêng tại `%LOCALAPPDATA%\\CyanDealScanner\\product_intelligence.db`; lịch sử bắt đầu từ lần đầu Cyan ghi nhận, không phải lịch sử giá đầy đủ trước đó.
- Phân loại ngành hàng hiện dùng quy tắc từ khóa và dữ liệu tên sản phẩm; chưa phải phân loại AI bao phủ mọi ngành.
- Khi TinyFish API key và Profile ID đã cấu hình, module có thể yêu cầu agent đọc trang sản phẩm và các voucher đang hiển thị trong phiên trình duyệt. Tác vụ chỉ đọc: không bấm nhận/lưu voucher, không áp mã, không thêm giỏ và không đặt hàng.
- Voucher và link lưu mã được xem là ứng viên chưa xác minh. Phiên bản hiện tại chưa tự thử áp voucher trong checkout, nên không khẳng định mã dùng được hoặc giá cuối cùng. Chỉ đánh dấu xác minh khi có bằng chứng trạng thái áp dụng thực tế từ một luồng kiểm tra riêng.
- Link lưu mã chỉ được cung cấp khi trang thực sự hiển thị URL tương ứng; không tự tạo link voucher. Một số sàn có thể không cung cấp link riêng hoặc chỉ hiển thị voucher theo tài khoản/khu vực.
- Telegram product-link intake dùng Bot API `getUpdates`; không tương thích đồng thời với webhook hoặc một tiến trình khác đang đọc update của cùng bot. Tính năng nhận link hoạt động khi CyanDeal đang mở và bấm BẮT ĐẦU QUÉT.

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
