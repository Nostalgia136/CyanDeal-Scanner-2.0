# Thiết lập Firebase cho CyanDeal Multi-Device

Tài liệu này dành cho giai đoạn kết nối beta. Không cần làm ngay trong lúc bản EXE hiện tại vẫn đang được sử dụng.

## Vì sao cần Firebase?

Firebase chỉ làm nhiệm vụ đăng nhập Google, lưu cấu hình dùng chung và điều phối quyền quét giữa các thiết bị. Firebase không tự quét deal thay máy tính. Khi tất cả thiết bị đều tắt thì CyanDeal không quét.

## Các giá trị ứng dụng sẽ cần

- Firebase Web API Key
- Firebase Realtime Database URL
- Google OAuth Desktop Client ID
- Google OAuth Desktop Client Secret (nếu Google yêu cầu ở bước đổi authorization code)

Đây là cấu hình dự án. Không gửi mật khẩu Google, service-account JSON, private key hoặc mã khôi phục cho bất kỳ ai. CyanDeal không cần các thông tin quản trị đó.

## Tạo dự án

1. Đăng nhập Google và mở Firebase Console.
2. Tạo một dự án Firebase riêng tên CyanDeal.
3. Trong Authentication, bật Google làm nhà cung cấp đăng nhập.
4. Tạo Realtime Database ở chế độ khóa.
5. Giữ Realtime Database ở chế độ khóa. Xem file `firebase.database.rules.json` và tài liệu `docs/FIREBASE_DATABASE_RULES.md`; chỉ Publish sau khi đã chạy kiểm thử Firebase Emulator/Rules Unit Testing và chốt được giới hạn quyền của thiết bị bị thu hồi.
6. Trong Project settings, đăng ký một Web App để lấy Firebase Web API Key.
7. Trong Google Cloud Console của cùng dự án, cấu hình OAuth consent screen và tạo OAuth Client ID loại Desktop App.
8. Chỉ thêm đúng tài khoản Google của anh vào danh sách test users nếu màn hình consent đang ở chế độ Testing.

## Nguyên tắc miễn phí và bảo mật

- Chọn Firebase Spark (no-cost). Không bật billing và không nâng cấp tự động.
- Không tạo service account key.
- Không mở quyền đọc/ghi công khai cho Realtime Database.
- Không lưu Telegram Bot Token dạng văn bản thường, Firebase refresh token hoặc dữ liệu bí mật trong Firebase.
- Mỗi Windows PC lưu phiên đăng nhập Firebase bằng Windows DPAPI riêng trên máy đó.
- Yêu cầu chia sẻ Bot Token đang được triển khai theo hướng mã hóa phía ứng dụng. Nhánh beta hiện có primitive AES-256-GCM + PBKDF2-HMAC-SHA256 (600.000 vòng), salt/nonce ngẫu nhiên; chỉ ciphertext được phép lên Firebase. Chủ tài khoản sẽ nhập cùng một mật khẩu dài tối thiểu 16 ký tự trên từng PC. Primitive này chưa được nối vào giao diện và đồng bộ cấu hình; chưa được xem là tính năng hoàn tất. Không chép tệp DPAPI giữa các PC và tuyệt đối không lưu Bot Token/mật khẩu dạng rõ trên Realtime Database.
- Nếu Firebase vượt hạn mức miễn phí, ứng dụng phải báo Offline/Quota và không được âm thầm tính phí.

## Trạng thái bảo mật hiện tại

- Đã bổ sung file `firebase.database.rules.json`: mặc định từ chối, chỉ cho phép người dùng đã đăng nhập truy cập namespace thuộc UID của chính họ; namespace ngoài schema bị từ chối.
- Đây mới là lớp cô lập theo tài khoản, chưa phải cơ chế thu hồi quyền bảo mật ở cấp thiết bị. Các PC đăng nhập cùng Google UID vẫn nằm trong cùng ranh giới tin cậy; thu hồi thiết bị hiện chỉ có thể được ứng dụng thực thi, không thể chống một PC đã bị thu hồi cố tình gọi REST trực tiếp.
- Chưa chạy Firebase Emulator/Rules Unit Testing và chưa kiểm thử luồng thu hồi thiết bị. Vì vậy chưa Publish Rules, chưa đưa API key/Database URL vào ứng dụng và chưa bật đăng nhập/đồng bộ thật.

## Lưu ý trước khi kết nối thật

Mã nguồn hiện đang ở giai đoạn nền tảng. Cần hoàn tất giao diện đăng nhập, đồng bộ cấu hình, kiểm soát thiết bị và kiểm thử lease trước khi đưa các giá trị dự án vào bản beta. Không nhập thông tin dự án vào EXE hiện tại.
