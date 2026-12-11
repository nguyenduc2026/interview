# Kế hoạch viết series Java Spring Boot

Danh sách bài xem ở [overview.md](overview.md). File này chỉ quản lý **thứ tự viết** và **trạng thái review**.

## Cách làm

- Viết theo **đợt**, mỗi đợt 3–5 bài cùng chủ đề để review một lần cho liền mạch.
- Xong một đợt thì **dừng lại**, chờ review. Chưa duyệt thì không sang đợt sau.
- Phản hồi khi review mà áp dụng được cho mọi bài (văn phong, độ dài, format) thì ghi vào mục "Phản hồi review đã chốt" trong skill `interview-blog`, để các bài sau tự áp dụng. Phản hồi riêng cho một bài thì chỉ sửa bài đó.
- Thứ tự ưu tiên: câu hay bị hỏi nhất và bài toán thực tế lên trước, phần dễ tự học (Java Core, behavioral) để sau.

## Các đợt

| Đợt | Bài | Chủ đề | Vì sao xếp ở đây | Trạng thái |
|-----|-----|--------|------------------|------------|
| 0 | 08 | `@Transactional` không rollback | Bài mẫu để chốt văn phong | ✔️ Đã duyệt |
| 1 | 34, 35, 36 | Transaction giữa 2 service, export 1 triệu dòng, import 1 triệu dòng | Bài toán thực tế bạn quan tâm nhất. Đồng thời **thử format Phần 7** (bảng so sánh + STAR), format này chưa có bài mẫu | ✔️ Đã duyệt |
| 2 | 09, 10, 11, 12 | JPA N+1, LazyInitializationException, bean giữ state, circular dependency | Nhóm Spring/JPA hay hỏi nhất, liền mạch với bài 08 | ✔️ Đã duyệt |
| 3 | 17, 18, 19, 20 | Index, bán vượt tồn kho, deadlock, phân trang | Database là chỗ dễ ghi điểm | ✔️ Đã duyệt |
| 4 | 21, 50, 51, 63 | Migration, viết SQL trực tiếp (2 bài), HikariCP cạn kết nối | Database (2): viết SQL tại chỗ và lỗi kết nối hay gặp ở production | ✔️ Đã duyệt |
| 5 | 52, 53, 54, 55 | Strategy thay `if-else`, interface vs abstract class, SOLID, pattern trong Spring | Thiết kế code: gần như buổi phỏng vấn nào cũng hỏi | ✔️ Đã duyệt |
| 6 | 37, 38, 39, 40 | Job chạy trùng, Kafka trùng message, retry webhook, dữ liệu lệch giữa 2 service | Thực tế: độ tin cậy hệ thống phân tán | ✔️ Đã duyệt |
| 7 | 22, 23, 24, 25 | Idempotency, thiết kế REST, rate limit, circuit breaker | API, nối tiếp đợt 6 | ✔️ Đã duyệt |
| 8 | 13, 14, 15, 16 | JWT + Security, Filter/Interceptor/AOP, xử lý lỗi, auto-config | Hoàn thành phần Spring | ✔️ Đã duyệt |
| 9 | 56, 57, 58 | SQL injection/XSS/CSRF, IDOR, lộ secret | Bảo mật, nối tiếp Spring Security ở đợt 8 | ✅ Đã viết, chờ review |
| 10 | 59, 60, 61, 62 | Viết test, Testcontainers, Dockerfile, graceful shutdown | Testing và deploy | ⬜ |
| 11 | 41, 42, 43, 44, 45 | Cache lệch, dashboard chậm, full-text search, upload file lớn, gửi email hàng loạt | Thực tế: hiệu năng và dữ liệu lớn | ⬜ |
| 12 | 26, 27, 28, 29, 30 | Cache, message queue + Kafka vs RabbitMQ, URL shortener, hệ thống thông báo, microservices | System design. Lúc này đã có đủ nền từ các đợt trước | ⬜ |
| 13 | 01, 02, 03, 04 | HashMap, race condition, ConcurrentModification, OOM | Java Core (1) | ⬜ |
| 14 | 05, 06, 07 | CompletableFuture + Virtual Threads, Optional, Java hiện đại | Java Core (2) | ⬜ |
| 15 | 46, 47, 48, 49, 64 | Timezone, tiền lệch, migrate dữ liệu, debug production, correlation ID | Thực tế: những bài còn lại, nhóm vận hành và debug | ⬜ |
| 16 | 31, 32, 33 | Kể dự án, bug khó nhất, deal lương | Viết sau cùng để lấy ví dụ từ toàn bộ series | ⬜ |

**Series riêng (lên kế hoạch sau khi xong series này):** Laravel, React, DSA.

Ký hiệu trạng thái: ⬜ chưa viết · ✍️ đang viết · ✅ đã viết, chờ review · ✔️ đã duyệt

## Cần kiểm chứng sau (chưa chạy thử code)

Các đoạn code dưới đây viết theo tài liệu, chưa dựng project chạy thử. Khi có thời gian thì dựng project nhỏ kiểm tra, sai thì sửa bài.

- [ ] **Bài 24** ([24-rate-limit-doi-tac-goi-don-dap.md](sources/docs/04-api/24-rate-limit-doi-tac-goi-don-dap.md), `SecurityConfig`): `addFilterAfter(rateLimitFilter, ApiKeyAuthenticationFilter.class)`, tức đặt một filter tự viết sau một filter tự viết khác. Cần xác nhận Spring Security 6 nhận được thứ tự của filter tự viết vừa thêm bằng `addFilterBefore`. Nếu không thì đổi sang đặt cả 2 tương đối với `AuthorizationFilter`.
- [ ] **Bài 25** ([25-service-ngoai-treo-keo-sap-he-thong.md](sources/docs/04-api/25-service-ngoai-treo-keo-sap-he-thong.md), test cuối mục 4): cách dùng `wiremock-spring-boot`, gồm `@EnableWireMock(@ConfigureWireMock(name = ..., baseUrlProperties = ...))` và `@InjectWireMock("ahamove") WireMockServer`. Cần xác nhận tên annotation, thuộc tính và kiểu field đúng với version hiện tại của thư viện.

## Ước lượng

- Mỗi bài khoảng 5–8k token output, mỗi đợt khoảng 20–40k.
- Một session có thể viết 2–3 đợt nếu review nhanh.
