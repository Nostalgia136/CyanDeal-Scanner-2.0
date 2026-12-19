# CyanDeal Scanner 2.0 — Telegram Edition

## Phòng thử nghiệm ngoại tuyến (CyanDeal Test Lab)

Chạy công cụ xem trước mà không cần gửi tin Telegram hoặc build EXE:

```bash
python test_lab.py
```

Test Lab gọi trực tiếp bộ dựng cảnh báo `TelegramChannelWatcher._relay_post` của CyanDeal. Hàm gửi Telegram được chặn bằng mock trong lúc xem trước; Lab không dùng Bot Token thật, không gọi mạng và không thay đổi trạng thái bot đang chạy.

Các tình huống gồm Deal thường, Nhóm lỗi giá, nhiều sản phẩm, nội dung dài và giảm tiền mặt 500.000đ. Anh có thể xem nội dung rút gọn/mở rộng, số nút MUA NGAY, link sản phẩm, kết quả bộ lọc và nguyên tắc chỉ quét các kênh đang bật ON trong cấu hình ứng dụng. Nếu nội dung chạm giới hạn cắt 3.900 ký tự, Lab sẽ hiện cảnh báo thay vì giấu đi.

Chạy kiểm thử tự động cho Lab:

```bash
python -m unittest tests.test_test_lab -v
```

Giới hạn: Lab xác nhận nội dung do bộ dựng cảnh báo tạo ra và luồng dữ liệu giả lập; nó không xác nhận ảnh từ trang bán hàng có tải được ngoài đời, kênh Telegram có truy cập được, Telegram API chấp nhận Rich Message, hay bot chạy liên tục trên Windows. Các mục đó cần kiểm thử tích hợp riêng.

## Mục tiêu phiên bản

CyanDeal theo dõi các kênh Telegram công khai do người dùng thêm vào danh sách và đang bật ON; chỉ các kênh ON mới được đưa vào hàng đợi quét và chuyển cảnh báo về nhóm Telegram của người dùng. Không khóa số lượng kênh cố định.

**Phiên bản Telegram Edition không sử dụng TinyFish, không quét sản phẩm trên sàn, không đọc link sản phẩm riêng, không phân tích voucher và không dùng Telegram bot để nhận link riêng.** Ứng dụng không gọi TinyFish API, không cần API Key/Profile ID và không có chức năng mở khóa TinyFish.

## Chức năng

- Theo dõi song song tất cả kênh công khai đang bật ON (không khóa cứng số lượng). Các kênh mẫu ban đầu có thể bật/tắt hoặc bổ sung trong tab Quản lý kênh:
  - `@cuongtruewireless`
  - `@ankervn`
  - `@congdongchoisacvn`
  - `@gocsandeal`
  - `@stevendealcongnghe`
  - `@hoisansalepc`
  - `@sansalelinhkienpc1`
- Kiểm tra khoảng 30 giây/lần. Các kênh được tải đồng thời; kênh phản hồi trước được xử lý trước.
- Lần đầu theo dõi, ứng dụng lấy bài mới nhất của từng kênh làm mốc và bỏ qua bài cũ. Những lần sau chỉ xử lý bài mới.
- Nhóm Deal Cyan ưu tiên không bỏ sót: không bắt buộc bài phải có mã voucher, phần trăm giảm, giá tiền hay từ khóa sale/deal. Chỉ cần nhận diện được sản phẩm công nghệ/phụ kiện hoặc có link sản phẩm thuộc sàn là được chuyển tiếp.
- Bài viral không liên quan và sản phẩm ngoài nhóm công nghệ/phụ kiện vẫn bị loại.
- Nhóm Lỗi Giá giữ nguyên bộ lọc riêng: giảm từ 50%, cụm từ lỗi giá/kèo cực mạnh, hoặc bài sản phẩm phù hợp có lượng bình luận rất cao theo quy tắc hiện có.
- Phân biệt phần trăm giảm giá với phần trăm mã đã sử dụng.
- Gửi deal thường vào nhóm chính; tin nghi vấn lỗi giá vào nhóm riêng nếu đã cấu hình, nếu không sẽ gửi nhóm chính.
- Ưu tiên ảnh sản phẩm trong bài đăng; nếu bài không có ảnh, thử lấy ảnh xem trước từ link sản phẩm. Nếu không gửi được ảnh, gửi nội dung dạng chữ và ghi chẩn đoán.
- Tin cảnh báo được rút gọn để dễ xem trên điện thoại; link bài gốc nằm ngay dưới mô tả.
- Nút **Xem thêm** mở toàn bộ nội dung gốc và danh sách link sản phẩm.
- Mỗi link sản phẩm hợp lệ có một nút **MUA NGAY** riêng; không tự chọn duy nhất link đầu tiên khi bài có nhiều sản phẩm.
- Chống gửi trùng chéo giữa các kênh trong cửa sổ 20 phút.
- Tab **Quản lý người dùng** tự ghi nhận người nhắn /start, hiển thị tên, username và Telegram ID; Owner chọn người trong danh sách để cấp/thu hồi quyền.
- Owner có toàn quyền; Admin được cấp riêng từng lệnh: /recent, /status, /channels, /test và /admins.
- Bot hỗ trợ /start, /help, /status, /channels, /recent, /test, /admins; riêng Owner có /addadmin và /removeadmin.
- /recent mặc định xem deal đã gửi trong 20 phút gần nhất; có thể dùng /recent 10, /recent 20, /recent 25 hoặc /recent 60. Mỗi trang tối đa 10 deal.
- Có nút kiểm tra các kênh đang bật ON (chỉ đọc, không gửi tin và không thay đổi mốc bài) và nút gửi tin nhắn thử Telegram.

## Lịch săn deal trực tiếp trên Telegram (thử nghiệm)

Quản lý lịch ngay trong cuộc trò chuyện riêng với bot:

- `/lich` — xem lịch, dùng nút bên dưới từng lịch để bật/tắt hoặc xóa.
- `/taolich` — bot chờ tin nhắn tiếp theo; gửi theo dạng `19/12 12:00 Săn deal 100%, 5p`. Cũng có thể gửi nội dung ngay sau lệnh trên cùng một tin nhắn.
- Ngày dùng dạng ngày/tháng và tự lấy năm hiện tại; giờ 24 tiếng nhận các kiểu `9`, `9h`, `9:1`, `9:01`, `9h30`, `21:00`. Nếu chỉ nhập giờ thì phút mặc định là 00.
- Phần `, 5p` ở cuối là số phút nhắc trước. Nếu bỏ qua, mặc định nhắc trước 5 phút.
- `/sualich ID | YYYY-MM-DD giờ | Nội dung | phút` — sửa lịch; phần giờ cũng nhận định dạng linh hoạt như trên.
- `/batlich ID`, `/tatlich ID`, `/xoalich ID` — bật, tắt hoặc xóa theo mã lịch.
- Ví dụ: gửi `/taolich`, sau đó gửi `19/12 9:1 Săn deal 100%, 5p`.

Thời gian được hiểu theo múi giờ địa phương của máy Windows đang chạy CyanDeal tại lúc tạo lịch. Lịch được lưu bền vững và không mất khi khởi động lại ứng dụng. Bot gửi nhắc trước và nhắc đúng giờ vào cuộc trò chuyện Telegram nơi anh tạo lịch; sau khi gửi nhắc đúng giờ, lịch tự chuyển sang hoàn thành.

**Giới hạn vận hành của bản thử nghiệm:** bộ nhận lệnh và bộ hẹn giờ hiện chạy trong tiến trình CyanDeal đang mở nền. Không cần nhìn giao diện, nhưng máy tính và tiến trình CyanDeal phải đang chạy, có mạng và Telegram truy cập được thì mới gửi được nhắc. Nếu cần nhắc khi CyanDeal đã thoát hoàn toàn hoặc máy tính tắt, phải triển khai bot thành dịch vụ chạy độc lập/host riêng; bản này chưa làm điều đó.

## Cấu hình

1. Nhập Bot Token.
2. Nhập Chat ID nhóm chính.
3. Có thể nhập Chat ID nhóm lỗi giá.
4. Bấm **Lưu cấu hình** hoặc **Lưu & gửi tin thử**.
5. Bấm **BẮT ĐẦU THEO DÕI**.

Bot cần được thêm vào các nhóm và có quyền gửi tin. Token được lưu bằng Windows DPAPI; cấu hình và trạng thái theo dõi lưu trong:

`%LOCALAPPDATA%\\CyanDealScanner`

Dữ liệu theo dõi từng kênh được giữ qua các lần cập nhật EXE, vì vậy khi thay EXE không tự gửi lại toàn bộ bài cũ.

## Giới hạn cần biết

- Đây là polling trang xem trước công khai Telegram, không phải Telegram Push. Độ trễ phụ thuộc khả năng truy cập các trang xem trước.
- EXE phải đang mở và chế độ theo dõi phải bật. Khi đóng EXE, ứng dụng không chạy nền.
- Không cần quyền admin kênh và không truy cập nhóm riêng tư.
- Các tin chuyển tiếp là nội dung từ kênh nguồn, không phải xác minh giá cuối cùng, tồn kho hay điều kiện voucher. Anh nên mở link và kiểm tra trước khi mua.
- `@BXTLab` chưa có luồng preview công khai đọc được bằng cơ chế hiện tại nên chưa nằm trong danh sách mặc định.

## Build Windows EXE

GitHub Actions chạy unit tests, kiểm tra cú pháp và đóng gói `CyanDealScanner.exe`. Build thành công không thay thế việc thử mở EXE và gửi tin Telegram trên máy Windows thực tế.
