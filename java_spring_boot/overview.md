# Ôn phỏng vấn Backend Java Spring Boot qua bài toán thực tế

> Series blog cho dev Backend khoảng 3 năm kinh nghiệm, chuẩn bị phỏng vấn lên Mid/Senior.
> Mỗi bài bắt đầu từ **một lỗi hoặc bài toán có thật**, không phải từ định nghĩa.
>
> Stack dùng trong code mẫu: **Java 21, Spring Boot 3.x, Spring Data JPA (Hibernate 6), PostgreSQL**.

---

## 1. Cách viết mỗi bài

Bài nào cũng đi theo đúng 6 bước sau:

| # | Phần | Nội dung |
|---|------|----------|
| 1 | **Bối cảnh** | Chuyện xảy ra ở dự án: "API danh sách đơn hàng mất 4 giây…" |
| 2 | **Vì sao xảy ra** | Giải thích cơ chế bên dưới, chỉ vừa đủ để hiểu lỗi |
| 3 | **Cách sửa** | Code **trước / sau**, chạy được, có số liệu so sánh |
| 4 | **Trả lời phỏng vấn** | Câu hỏi interviewer sẽ đặt và cách trả lời trong 1–2 phút |
| 5 | **Câu hỏi đào sâu** | 2–3 câu interviewer hay hỏi tiếp, kèm gợi ý trả lời |
| 6 | **Ghi nhớ nhanh** | 3–5 gạch đầu dòng để đọc lại trước buổi phỏng vấn |

Mỗi bài dài khoảng 5–10 phút đọc.

---

## 2. Danh sách bài

### Phần 1: Java Core qua các bug thực tế

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| 01 | Bỏ object vào HashMap rồi `get()` lại ra `null` | `equals`/`hashCode`, HashMap hoạt động thế nào, key mutable |
| 02 | Đếm lượt xem bị thiếu khi nhiều người truy cập cùng lúc | Race condition, `synchronized`, `AtomicInteger`, `ConcurrentHashMap` |
| 03 | Xóa phần tử trong vòng `for` thì văng `ConcurrentModificationException` | Iterator, fail-fast, `removeIf` |
| 04 | App chạy 3 ngày thì chết vì `OutOfMemoryError` | Heap/Stack, GC, memory leak, đọc heap dump |
| 05 | Gọi 3 API bên ngoài tuần tự mất 3 giây | `CompletableFuture`, thread pool, Virtual Threads (Java 21) |
| 06 | `NullPointerException` ở production và cách dùng `Optional` cho đúng | Optional: dùng đúng và dùng sai |
| 07 | Viết Java hiện đại: refactor code cũ bằng Stream, `record`, sealed class, switch pattern matching, và khi nào **không nên** dùng Stream | Stream API, các tính năng Java 17–21, hiệu năng, độ dễ đọc |

### Phần 2: Spring Boot, những lỗi ai cũng từng gặp

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| ✅ 08 | [Có `@Transactional` mà lỗi vẫn không rollback](sources/docs/02-spring-boot/08-transactional-khong-rollback.md) | Proxy, self-invocation, checked exception, propagation |
| ✅ 09 | [Trang danh sách đơn hàng chạy 301 câu query](sources/docs/02-spring-boot/09-danh-sach-don-hang-301-query.md) | Hibernate N+1, `JOIN FETCH`, `@EntityGraph`, batch size |
| ✅ 10 | [Tắt Open Session in View xong, API văng `LazyInitializationException`](sources/docs/02-spring-boot/10-lazy-initialization-exception.md) | Lazy loading, Open Session in View, DTO projection |
| ✅ 11 | [User A nhìn thấy dữ liệu của user B](sources/docs/02-spring-boot/11-user-a-thay-du-lieu-user-b.md) | Bean singleton giữ state, bean scope, thread-safety |
| ✅ 12 | [Nâng cấp Spring Boot xong, app không khởi động được vì circular dependency](sources/docs/02-spring-boot/12-circular-dependency.md) | Constructor injection, IoC/DI, cách tách service |
| ✅ 13 | [Đổi mật khẩu xong, kẻ gian vẫn dùng token cũ thêm 7 ngày](sources/docs/02-spring-boot/13-jwt-refresh-token.md) | Spring Security filter chain, stateless auth |
| ✅ 14 | [Thêm interceptor để log request, mọi API POST báo thiếu request body](sources/docs/02-spring-boot/14-filter-interceptor-aop.md) | Filter, Interceptor, AOP: khác nhau thế nào, khi nào dùng cái nào |
| ✅ 15 | [Mỗi API trả lỗi một kiểu, có chỗ còn lộ cả câu SQL ra ngoài](sources/docs/02-spring-boot/15-chuan-hoa-format-loi.md) | `@RestControllerAdvice`, chuẩn hóa format lỗi |
| ✅ 16 | [Thêm một thư viện dùng chung, service không có database đòi cấu hình DataSource](sources/docs/02-spring-boot/16-auto-configuration.md) | Auto-configuration, `@Conditional`, tự viết một starter nhỏ |

### Phần 3: Database, chỗ dễ ghi điểm nhất

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| ✅ 17 | [Query mất 8 giây trên bảng 5 triệu dòng](sources/docs/03-database/17-query-8-giay-bang-5-trieu-dong.md) | Index B-Tree, `EXPLAIN`, composite index, quy tắc leftmost prefix |
| ✅ 18 | [Flash sale 100 sản phẩm mà bán ra 137 đơn](sources/docs/03-database/18-flash-sale-ban-vuot-ton-kho.md) | Isolation level, optimistic lock (`@Version`), `SELECT … FOR UPDATE` |
| ✅ 19 | [Log báo deadlock lúc 2 giờ sáng](sources/docs/03-database/19-deadlock-luc-2-gio-sang.md) | Deadlock xảy ra thế nào, cách đọc log, cách tránh |
| ✅ 20 | [Mở trang 10.000 của danh sách thì mất 2 giây](sources/docs/03-database/20-phan-trang-trang-10000-cham.md) | Offset pagination vs keyset/cursor pagination |
| ✅ 21 | [Một migration đổi tên cột làm cả hệ thống đứng 4 phút](sources/docs/03-database/21-migration-khong-dung-he-thong.md) | Flyway/Liquibase, chiến lược expand-contract |
| ✅ 50 | [Viết SQL tại chỗ: top 3 sản phẩm bán chạy mỗi tháng](sources/docs/03-database/50-sql-top-3-san-pham-moi-thang.md) | `GROUP BY`/`HAVING`, CTE, window function (`ROW_NUMBER`, `RANK`, `DENSE_RANK`) |
| ✅ 51 | [Viết SQL tại chỗ: khách chưa từng mua hàng và email bị trùng](sources/docs/03-database/51-sql-khach-chua-mua-va-du-lieu-trung.md) | Các loại JOIN, `NOT EXISTS` vs `NOT IN` (bẫy `NULL`), self join |

### Phần 4: Thiết kế API

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| ✅ 22 | [User bấm "Thanh toán" 2 lần và bị trừ tiền 2 lần](sources/docs/04-api/22-bam-thanh-toan-2-lan.md) | Idempotency key, chống request trùng |
| ✅ 23 | [API đơn hàng trả 200 cho mọi lỗi, đổi một field là app cũ crash](sources/docs/04-api/23-thiet-ke-rest-api-don-hang.md) | Đặt tên resource, status code, versioning, phân trang |
| ✅ 24 | [Một đối tác gọi API 3.000 lần mỗi giây, cả hệ thống chậm theo](sources/docs/04-api/24-rate-limit-doi-tac-goi-don-dap.md) | Rate limiting: token bucket, Redis, Bucket4j |
| ✅ 25 | [Một API bên ngoài bị treo, cả hệ thống sập theo](sources/docs/04-api/25-service-ngoai-treo-keo-sap-he-thong.md) | Timeout, retry, circuit breaker (Resilience4j) |

### Phần 5: System design cho Mid-level

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| 26 | Traffic tăng gấp 10 lần thì trang chủ chậm | Cache Redis, cache-aside, invalidation, cache stampede |
| 27 | API đăng ký chậm vì phải chờ gửi email | Message queue, xử lý async, so sánh Kafka và RabbitMQ, khi nào chọn cái nào |
| 28 | Thiết kế URL shortener, làm như một buổi phỏng vấn thật | Ước lượng tải, sinh ID, chọn database, cache, scale |
| 29 | Thiết kế hệ thống gửi thông báo (email, push, SMS) | Queue, retry, xử lý trùng, ưu tiên |
| 30 | Có nên tách microservices không? | Trade-off giữa monolith và microservices, khi nào **chưa** nên tách |

### Phần 6: Vòng nói chuyện và deal lương

| # | Bài toán | Nội dung |
|---|----------|----------|
| 31 | "Giới thiệu dự án gần nhất của bạn" | Kể theo STAR, chọn chi tiết kỹ thuật nào để nói |
| 32 | "Bug khó nhất bạn từng xử lý là gì?" | Chuẩn bị sẵn 3 câu chuyện, dùng lại được cho nhiều câu hỏi |
| 33 | Deal lương và câu hỏi nên hỏi lại nhà tuyển dụng | Cách đưa ra con số, đọc tín hiệu từ công ty |

### Phần 7: Bài toán thực tế ở dự án (kinh nghiệm xử lý)

Phần này để trả lời câu *"Kể một vấn đề khó bạn từng giải quyết"*. Mỗi bài là một tình huống hay gặp, có so sánh nhiều cách làm và lý do chọn cách nào.

| # | Bài toán | Kiến thức / giải pháp |
|---|----------|------------------------|
| ✅ 34 | [Transaction xuyên 2 service: Order tạo đơn, Payment trừ tiền, một bên lỗi thì xử lý sao?](sources/docs/07-real-world/34-transaction-giua-2-service.md) | Vì sao không dùng 2PC, Saga (choreography vs orchestration), bù trừ (compensation), Outbox pattern |
| ✅ 35 | [Export Excel 1 triệu dòng mà server không chết vì OOM](sources/docs/07-real-world/35-export-excel-1-trieu-dong.md) | Đọc stream từ DB (`fetchSize`, `Stream<T>`), `SXSSFWorkbook`, CSV vs Excel, job async + link tải về |
| ✅ 36 | [Import file 1 triệu dòng: nhanh, đúng, báo được dòng lỗi](sources/docs/07-real-world/36-import-1-trieu-dong.md) | JDBC batch insert, vì sao `IDENTITY` làm hỏng batching, `COPY` của PostgreSQL, xử lý theo chunk, Spring Batch, file báo lỗi |
| ✅ 37 | [Scale lên 3 instance, job `@Scheduled` chạy 3 lần và cộng tiền hoa hồng gấp 3](sources/docs/07-real-world/37-scheduled-chay-trung-nhieu-instance.md) | ShedLock, distributed lock bằng Redis/DB, job idempotent |
| ✅ 38 | [Kafka rebalance xong, kho bị trừ 2 lần và đơn đã giao quay về "Đang giao"](sources/docs/07-real-world/38-kafka-xu-ly-trung-sai-thu-tu.md) | At-least-once, idempotent consumer, partition key, dead letter topic |
| ✅ 39 | [Đối tác sập 2 tiếng, 4.000 webhook gửi đi mất trắng](sources/docs/07-real-world/39-retry-webhook-doi-tac.md) | Retry với exponential backoff + jitter, bảng retry, DLQ, giám sát |
| ✅ 40 | [Cuối tháng kế toán báo lệch 47 triệu giữa đơn hàng và thanh toán](sources/docs/07-real-world/40-doi-soat-du-lieu-lech-giua-2-service.md) | Eventual consistency, job đối soát (reconciliation), sửa dữ liệu an toàn |
| 41 | Cập nhật DB xong nhưng cache vẫn trả dữ liệu cũ | Cache invalidation, thứ tự update DB/xóa cache, delayed double delete, TTL |
| 42 | Trang báo cáo/dashboard chạy chậm, kéo chậm cả DB chính | Read replica, bảng tổng hợp sẵn, materialized view, chạy lúc thấp điểm |
| 43 | Tìm kiếm `LIKE '%abc%'` chậm trên bảng lớn | Full-text search của PostgreSQL, `pg_trgm`, khi nào cần Elasticsearch |
| 44 | Upload file vài GB qua API | Presigned URL (S3/MinIO), multipart upload, không cho file đi qua server |
| 45 | Gửi 100.000 email marketing mà không bị chặn | Queue, throttling, chia batch, theo dõi bounce |
| 46 | Đơn hàng đặt lúc 23h bị tính sang ngày hôm sau | Timezone, `Instant` vs `LocalDateTime`, lưu UTC, hiển thị theo giờ địa phương |
| 47 | Tổng tiền lệch vài đồng so với hóa đơn | `BigDecimal`, cách làm tròn, thứ tự tính thuế và giảm giá |
| 48 | Chuyển dữ liệu sang hệ thống mới khi hệ thống cũ vẫn đang chạy | Dual write, backfill, kiểm tra dữ liệu, cắt chuyển và rollback |
| 49 | Production chậm bất thường mà local không tái hiện được | Thread dump, heap dump, slow query log, APM/tracing, cách khoanh vùng nguyên nhân |

### Phần 8: Thiết kế code và bảo mật

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| ✅ 52 | [Hàm `if-else` 500 dòng tính phí ship cho 5 hãng vận chuyển](sources/docs/08-design-security/52-if-else-500-dong-tinh-phi-ship.md) | Strategy pattern, Open/Closed, inject `List`/`Map` các strategy trong Spring |
| ✅ 53 | [Sửa class cha một dòng, khách nhận 9 tin OTP: interface, abstract class hay composition?](sources/docs/08-design-security/53-ke-thua-hay-composition.md) | OOP qua ví dụ thật, sealed interface (Java 21), khi nào kế thừa gây hại |
| ✅ 54 | [Service 3.000 dòng mà không ai dám sửa](sources/docs/08-design-security/54-service-3000-dong-solid.md) | SOLID (SRP, DIP), cách tách service an toàn, layered vs hexagonal |
| ✅ 55 | [PR tự viết tay 4 design pattern mà Spring đã có sẵn](sources/docs/08-design-security/55-design-pattern-co-san-trong-spring.md) | Factory, Builder, Template Method (`JdbcTemplate`), Proxy, Observer (`ApplicationEvent`) |
| ✅ 56 | [Dùng JPA hết rồi mà pentest vẫn tìm ra SQL injection, kèm XSS và CSRF](sources/docs/08-design-security/56-sql-injection-xss-csrf.md) | Cách mỗi lỗi xảy ra trong code Spring, cách sửa, OWASP Top 10 |
| ✅ 57 | [Đổi 1024 thành 1023 trên URL, khách xem được đơn hàng của người khác](sources/docs/08-design-security/57-idor-doi-id-xem-don-nguoi-khac.md) | IDOR, phân quyền theo dữ liệu, `@PreAuthorize`, kiểm tra quyền sở hữu |
| ✅ 58 | [Xóa secret key khỏi code rồi, 3 ngày sau đối tác vẫn báo có giao dịch lạ](sources/docs/08-design-security/58-lo-secret-qua-log-va-git.md) | BCrypt/Argon2, che dữ liệu nhạy cảm khi log, quản lý secret (biến môi trường, Vault), đổi key |

### Phần 9: Testing và vận hành

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| 59 | "Bạn viết test thế nào?" | Unit test vs integration test, Mockito, khi nào nên và không nên mock, test pyramid |
| 60 | Test pass ở local nhưng fail trên CI, test dùng H2 chạy khác PostgreSQL | Testcontainers, test flaky, dữ liệu test độc lập |
| 61 | Docker image 800MB, app khởi động rất chậm | Multi-stage Dockerfile, layered jar, cấu hình JVM trong container |
| 62 | Mỗi lần deploy là rớt vài request | Graceful shutdown, readiness/liveness probe, rolling update |
| ✅ 63 | [Tải tăng thì API treo: `Connection is not available, request timed out after 30000ms`](sources/docs/09-testing-ops/63-hikaricp-can-ket-noi.md) | HikariCP pool cạn kết nối, transaction dài, gọi API ngoài trong transaction, chọn pool size |
| 64 | Có lỗi ở production nhưng không biết request nào gây ra | Structured logging, correlation ID (MDC), Micrometer Tracing |

> Các series riêng, viết sau khi xong series này:
> - **Laravel** và **React**: mỗi series khoảng 8–10 bài, cùng format.
> - **DSA** (`interview/dsa/`): khoảng 15 pattern hay gặp (two pointers, sliding window, hashmap, BFS/DFS…). Mỗi pattern có 1–2 bài LeetCode kèm lời giải Java. Format riêng vì đây là giải bài, không phải kể sự cố.

---

## 3. Bài mẫu

Văn phong và format chuẩn xem ở các bài đã viết:

- [Bài 08: Có `@Transactional` mà lỗi vẫn không rollback](sources/docs/02-spring-boot/08-transactional-khong-rollback.md): bài thường
- [Bài 34: Transaction xuyên 2 service](sources/docs/07-real-world/34-transaction-giua-2-service.md): bài Phần 7, có bảng so sánh các cách làm và câu chuyện STAR

---

## 4. Lịch ôn đề xuất (6 tuần, khoảng 1 giờ mỗi ngày)

| Tuần | Đọc | Thực hành |
|------|-----|-----------|
| 1 | Phần 1 (Java Core) + Phần 3 (Database, gồm cả viết SQL) | Tự chạy lại code mẫu, tự viết lại các câu SQL mà không xem đáp án |
| 2 | Phần 2 (Spring Boot) + Phần 8 (Thiết kế code, bảo mật) | Áp dụng 2–3 cách sửa vào chính dự án đang làm |
| 3 | Phần 4 (API) + Phần 5 (System design) | Vẽ lại thiết kế của bài 28 mà không xem đáp án |
| 4 | Phần 7 (bài toán thực tế) | Mỗi bài chọn ra 1 tình huống giống dự án của mình, viết thành câu chuyện STAR |
| 5 | Phần 9 (Testing, vận hành) | Viết Testcontainers test và Dockerfile cho dự án của mình |
| 6 | Phần 6 + đọc lại toàn bộ mục "Ghi nhớ nhanh" | Mock interview: Claude hỏi, bạn trả lời, Claude chấm |

---

## 5. Cấu trúc thư mục

```
interview/
└── java_spring_boot/
    ├── overview.md                 ← file này
    ├── plan.md                     ← thứ tự viết và trạng thái review
    └── sources/                    ← trang blog (MkDocs Material)
        ├── mkdocs.yml              ← cấu hình, bảng tên các phần
        ├── requirements.txt
        ├── hooks/forum.py          ← giao diện kiểu diễn đàn, feed trang chủ, số bài trong menu
        └── docs/                   ← BÀI VIẾT nằm ở đây
            ├── index.md            ← trang chủ (feed tự sinh)
            ├── tags.md
            ├── assets/             ← CSS, JS
            ├── 01-java-core/
            │   ├── 01-hashmap-get-ra-null.md
            │   └── ...
            ├── 02-spring-boot/
            ├── ...
            └── 09-testing-ops/
```

Xem trên máy: `cd sources` → `.venv\Scripts\mkdocs serve` → mở http://127.0.0.1:8000. Đẩy lên nhánh `main` thì GitHub Actions tự deploy.

---

## Cần bạn chốt trước khi viết

- [x] Danh sách bài: thêm Phần 8, Phần 9, 2 bài SQL, tách DSA thành series riêng (đã chốt)
- [x] Độ dài: giữ độ sâu khoảng 10–12 phút đọc mỗi bài (đã chốt)
- [x] Code mẫu dùng **Java 21 + Spring Boot 3** (đã chốt)
- [ ] Có cần thêm bản tiếng Anh cho phần "Trả lời phỏng vấn" không?
