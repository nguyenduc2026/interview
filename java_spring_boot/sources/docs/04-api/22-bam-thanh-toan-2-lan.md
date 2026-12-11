---
title: "User bấm Thanh toán 2 lần và bị trừ tiền 2 lần"
number: 22
read_time: 11
frequency: 5
level: Mid
description: "Disable nút bấm và kiểm tra trạng thái đơn đều không chặn được request trùng. Idempotency key hoạt động thế nào, lưu ở đâu, trả gì cho request gọi lại, và vì sao vẫn cần ràng buộc ở database."
tags:
  - api
  - idempotency
  - transaction
  - postgresql
---

# Bài 22: User bấm "Thanh toán" 2 lần và bị trừ tiền 2 lần

> **Phần 4: Thiết kế API** · Thời gian đọc: ~11 phút · Stack: Java 21, Spring Boot 3.x, Spring Data JPA, PostgreSQL
>
> **Sau bài này bạn trả lời được:** Idempotency là gì, API nào cần? Thiết kế idempotency key thế nào? Hai request trùng đến cùng lúc thì xử lý ra sao?

---

## 1. Bối cảnh

App có tính năng **nạp tiền vào ví** từ thẻ đã liên kết. Ticket từ CSKH:

> "Khách nạp 500.000đ, bị trừ **1.000.000đ** từ thẻ, ví được cộng 1.000.000đ. Khách nói chỉ bấm một lần, nhưng mạng lúc đó rất chậm."

Log của API gateway:

```
10:42:17.204  POST /api/wallet/top-ups  user=88123  amount=500000  → 201  (11.8s)
10:42:27.391  POST /api/wallet/top-ups  user=88123  amount=500000  → 201  (2.1s)
```

Hai request giống hệt nhau, cách nhau 10 giây. Request đầu xử lý mất gần 12 giây vì cổng thanh toán chậm. App đặt timeout 10 giây, thấy timeout thì tự gửi lại. Server không biết đây là **lần gửi lại**, nên coi là một lần nạp mới.

Code của API:

```java
@PostMapping("/api/wallet/top-ups")
@ResponseStatus(HttpStatus.CREATED)
public TopUpResponse topUp(@RequestBody @Valid TopUpRequest req, @AuthenticationPrincipal AppUser user) {
    return topUpService.topUp(user.id(), req.cardId(), req.amount());
}
```

Team đã làm 2 việc để chống bấm trùng: app disable nút "Nạp tiền" sau khi bấm, và server giới hạn "mỗi user tối đa 5 lần nạp mỗi phút". Cả hai đều không giúp gì trong trường hợp này.

---

## 2. Vì sao xảy ra: client không biết request đầu đã thành công chưa

Khi request bị timeout, client rơi vào trạng thái **không biết**: server có thể chưa nhận được, đang xử lý, hoặc đã xử lý xong nhưng response bị mất trên đường về.

```
App                         Server                        Cổng thanh toán
 │── POST top-up ──────────►│── charge 500k ─────────────►│
 │                          │          (chậm 11 giây)     │
 │  10s: timeout!           │◄── OK ──────────────────────│
 │  "chắc lỗi, gửi lại"     │── 201 ──► (app đã bỏ cuộc, response rơi mất)
 │── POST top-up ──────────►│── charge 500k LẦN 2 ───────►│   ✗ trừ tiền 2 lần
```

Gửi lại là hành vi **đúng** của client: gặp timeout mà không gửi lại thì khách có thể nạp mãi không được. Request trùng còn đến từ nhiều nguồn khác: bấm 2 lần trước khi nút kịp disable, 2 tab trình duyệt, thư viện HTTP tự retry, job phía đối tác chạy lại.

HTTP định nghĩa rõ method nào được gọi lại an toàn:

| Method | Idempotent theo đặc tả HTTP | Gọi lại nhiều lần |
|---|---|---|
| `GET`, `HEAD` | Có | Không đổi gì |
| `PUT /resources/{id}` | Có | Ghi đè cùng một giá trị, kết quả như gọi một lần |
| `DELETE /resources/{id}` | Có | Lần sau không còn gì để xóa |
| `POST` | **Không** | Mỗi lần có thể tạo thêm một bản ghi, một lần trừ tiền |
| `PATCH` | **Không** đảm bảo | Ví dụ `{"balance": "+100"}` gọi 2 lần là cộng 2 lần |

`POST /top-ups` không idempotent. Đó là việc của mình phải làm cho nó idempotent.

Quy tắc rút ra: **API nào làm thay đổi tiền hoặc tạo bản ghi đều phải chịu được việc bị gọi lại. Cùng một ý định của người dùng chỉ được thực hiện một lần, và lần gọi lại phải nhận đúng kết quả của lần đầu.**

---

## 3. Các cách làm

### Cách 1: Chặn ở giao diện (cần, nhưng không đủ)

Disable nút sau khi bấm, hiện trạng thái "Đang xử lý". Cách này giảm được bấm trùng, nhưng không chặn được việc app tự gửi lại khi timeout, 2 tab, hay retry ở tầng mạng. **Không bao giờ** dùng nó làm lớp bảo vệ duy nhất.

Rate limit "5 lần mỗi phút" cũng không giải quyết được, vì nó chỉ giới hạn số lượng, không phân biệt được *"nạp thêm lần nữa"* với *"gửi lại lần trước"*.

### Cách 2: Ràng buộc tự nhiên trong database

Nếu nghiệp vụ có sẵn một **khóa tự nhiên** thì dùng nó. Ví dụ: *"mỗi đơn chỉ được thanh toán thành công một lần"*:

```sql
CREATE UNIQUE INDEX uq_payment_order_active
    ON payment (order_id) WHERE status IN ('PENDING', 'SUCCEEDED');
```

Và chuyển trạng thái bằng `UPDATE` có điều kiện, không đọc rồi mới ghi (bài 18, bài 37):

```sql
UPDATE orders SET status = 'PAID' WHERE id = :id AND status = 'PENDING';   -- 0 dòng: đã thanh toán rồi
```

Nhưng nạp tiền thì **không có khóa tự nhiên**: một user có thể nạp 500.000đ hai lần liên tiếp một cách hợp lệ. Server không có cách nào tự phân biệt "nạp lần 2" với "gửi lại lần 1". Chỉ client mới biết, và client phải nói cho server biết.

### Cách 3: Idempotency key

Client sinh một id duy nhất (UUID) cho **mỗi ý định** của người dùng, gửi trong header. Gửi lại thì dùng lại đúng key đó:

```
POST /api/wallet/top-ups
Idempotency-Key: 7d3f9c2e-5b1a-4e8f-9a6d-2c4b8e1f0a37
{"cardId": 12, "amount": 500000}
```

Server lưu key cùng kết quả xử lý. Gặp lại key cũ thì **trả lại đúng response cũ**, không xử lý lần nữa:

```
Request đến với key K
  ├─ K chưa có              → xử lý, lưu (K, response) → trả response
  ├─ K có, đã xong          → trả lại response đã lưu (không xử lý lại)
  ├─ K có, đang xử lý       → chờ, hoặc trả 409 "request đang được xử lý"
  └─ K có, nhưng body khác  → 422: client dùng lại key cho một yêu cầu khác (bug phía client)
```

Ba chi tiết hay bị làm sai:

- **Key phải gắn với user.** Khóa chính là `(user_id, idempotency_key)`, không phải chỉ `idempotency_key`. Nếu không, user A gửi key của user B là đọc được response của B.
- **Lưu kèm "dấu vân tay" của request** (hash của method, path và body), để phát hiện việc dùng lại key cho một request khác.
- **Lưu key và việc nghiệp vụ trong cùng transaction.** Lưu key ở một chỗ (ví dụ Redis) mà nghiệp vụ ở chỗ khác thì luôn có lúc một bên thành công còn bên kia thì không.

Header `Idempotency-Key` là cách làm phổ biến (Stripe, PayPal, Adyen đều dùng), và đang được IETF chuẩn hóa trong bản draft *The Idempotency-Key HTTP Header Field*. Bản draft gợi ý trả `400` khi thiếu key với API bắt buộc có key, `409` khi request cùng key đang được xử lý, và `422` khi key bị dùng lại với body khác.

**Client sinh key lúc nào?** Khi người dùng bắt đầu một ý định, ví dụ lúc mở màn hình xác nhận nạp tiền. Mọi lần gửi lại do timeout hay lỗi mạng đều dùng lại key đó. Người dùng sửa số tiền hoặc bấm "Nạp thêm" thì mới sinh key mới.

### Cách 4: Gọi ra ngoài thì truyền idempotency xuống tiếp

Server chống trùng được trong DB của mình, nhưng lời gọi **trừ tiền thẻ** đi sang cổng thanh toán. Nếu server gọi cổng thanh toán, bị timeout, rồi chính server tự retry, thì cổng thanh toán cũng phải biết đó là lần gọi lại. Cổng thanh toán nào cũng có cơ chế này: Stripe nhận header `Idempotency-Key`, VNPay yêu cầu mã giao dịch `vnp_TxnRef` không trùng trong ngày. Dùng **id của bản ghi top-up** làm mã đó, để một top-up chỉ bao giờ tương ứng với một giao dịch ở cổng.

### So sánh các cách

| Cách | Chặn được | Không chặn được | Khi nào dùng |
|---|---|---|---|
| Disable nút, rate limit | Bấm 2 lần nhanh | Timeout rồi gửi lại, 2 tab, retry tầng mạng | Luôn làm, nhưng chỉ để cải thiện trải nghiệm |
| Ràng buộc tự nhiên (unique, `UPDATE` có điều kiện) | Mọi request trùng của cùng một khóa nghiệp vụ | Nghiệp vụ không có khóa tự nhiên | Khi có khóa tự nhiên: thanh toán đơn, tạo bản ghi theo mã ngoài |
| **Idempotency key** | Mọi request trùng, trả lại đúng kết quả cũ | Client không gửi key, hoặc sinh key mới mỗi lần gửi lại | API tạo tài nguyên hoặc chuyển tiền không có khóa tự nhiên, API công khai cho đối tác |
| Truyền key xuống hệ thống ngoài | Trùng ở tầng gọi cổng thanh toán | | Mọi lời gọi ra ngoài làm thay đổi tiền |

Thực tế dùng kết hợp: idempotency key ở API, ràng buộc tự nhiên ở DB làm chốt chặn cuối, và mã giao dịch duy nhất khi gọi ra ngoài.

---

## 4. Code sau khi sửa

```sql
CREATE TABLE idempotency_record (
    user_id          BIGINT       NOT NULL,
    idempotency_key  UUID         NOT NULL,
    fingerprint      VARCHAR(64)  NOT NULL,          -- SHA-256 của method + path + body
    response_status  INT,
    response_body    JSONB,
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, idempotency_key)
);
```

Phần xử lý idempotency, dùng lại được cho mọi API:

```java
@Service
@RequiredArgsConstructor
public class IdempotencyService {

    private final JdbcClient jdbc;
    private final TransactionTemplate tx;
    private final ObjectMapper json;

    public <T> ResponseEntity<T> execute(long userId, UUID key, String fingerprint, Class<T> bodyType,
                                         Supplier<ResponseEntity<T>> action) {
        return tx.execute(status -> {
            int inserted = jdbc.sql("""
                    INSERT INTO idempotency_record (user_id, idempotency_key, fingerprint)
                    VALUES (:userId, :key, :fp)
                    ON CONFLICT DO NOTHING
                    """)
                    .param("userId", userId).param("key", key).param("fp", fingerprint)
                    .update();

            if (inserted == 0) {                                   // key đã tồn tại
                return replay(userId, key, fingerprint, bodyType);
            }

            ResponseEntity<T> response = action.get();             // chạy nghiệp vụ, CÙNG transaction
            jdbc.sql("""
                    UPDATE idempotency_record
                    SET response_status = :status, response_body = CAST(:body AS jsonb)
                    WHERE user_id = :userId AND idempotency_key = :key
                    """)
                    .param("status", response.getStatusCode().value())
                    .param("body", toJson(response.getBody()))
                    .param("userId", userId).param("key", key)
                    .update();
            return response;
        });
    }

    private <T> ResponseEntity<T> replay(long userId, UUID key, String fingerprint, Class<T> bodyType) {
        var saved = jdbc.sql("""
                SELECT fingerprint, response_status, response_body::text AS body
                FROM idempotency_record WHERE user_id = :userId AND idempotency_key = :key
                """)
                .param("userId", userId).param("key", key)
                .query((rs, n) -> new SavedResponse(rs.getString("fingerprint"),
                        rs.getInt("response_status"), rs.getString("body")))
                .single();

        if (!saved.fingerprint().equals(fingerprint)) {
            throw new IdempotencyKeyReusedException(key);          // → 422
        }
        return ResponseEntity.status(saved.status())
                .header("Idempotent-Replayed", "true")
                .body(fromJson(saved.body(), bodyType));
    }

    private record SavedResponse(String fingerprint, int status, String body) {}
    // toJson / fromJson: bọc ObjectMapper, đổi JsonProcessingException thành unchecked
}
```

Controller:

```java
@PostMapping("/api/wallet/top-ups")
public ResponseEntity<TopUpResponse> topUp(@RequestHeader("Idempotency-Key") UUID idempotencyKey,
                                           @RequestBody @Valid TopUpRequest req,
                                           @AuthenticationPrincipal AppUser user) {
    String fingerprint = Fingerprints.sha256("POST", "/api/wallet/top-ups", req);
    return idempotency.execute(user.id(), idempotencyKey, fingerprint, TopUpResponse.class,
            () -> ResponseEntity.status(HttpStatus.CREATED)
                    .body(topUpService.topUp(user.id(), req.cardId(), req.amount())));
}
```

Thiếu header `Idempotency-Key` thì Spring tự trả `400` (`MissingRequestHeaderException`), đúng với gợi ý của bản draft.

Vì sao chỉ một câu `INSERT ... ON CONFLICT DO NOTHING` mà xử lý được cả trường hợp 2 request **đến cùng lúc**? Request thứ hai chạm vào unique index đúng lúc request đầu chưa commit, nên PostgreSQL bắt nó **chờ**. Request đầu commit thì câu `INSERT` thứ hai trả về 0, và nó đọc được response đã lưu để trả lại. Request đầu lỗi và rollback thì bản ghi key biến mất cùng nó, và request thứ hai được chèn vào rồi xử lý như bình thường. Không cần thêm trạng thái `IN_PROGRESS` nào.

Có 2 điều cần biết về cách làm này:

- **Lỗi nghiệp vụ thì không được lưu lại.** Ví dụ thẻ bị từ chối: exception làm rollback cả bản ghi key, nên lần gửi lại sẽ chạy lại từ đầu. Với nạp tiền thì đây là hành vi mong muốn, vì khách có thể đổi thẻ hoặc thử lại. Nếu muốn lần gửi lại nhận đúng lỗi cũ thì lỗi nghiệp vụ phải được trả về dưới dạng response chứ không ném exception.
- **Request trùng phải chờ** trong suốt thời gian request đầu chạy, và cả hai cùng giữ connection trong lúc đó. Code trên để `topUp()` gọi cổng thanh toán ngay trong transaction cho gọn. Với cổng thanh toán chậm tới 11 giây như trong bối cảnh, bản chạy production nên tách thành 3 bước: ghi key và top-up ở trạng thái `PENDING` trong transaction thứ nhất, gọi cổng thanh toán ở ngoài transaction, rồi ghi kết quả và response ở transaction thứ hai (như bài 34 và bài 63). Lúc đó, request trùng gặp key đang `PENDING` thì nhận `409` kèm trạng thái hiện tại.

Dọn bảng định kỳ. Stripe giữ key ít nhất 24 giờ. Giữ khoảng 1–7 ngày là đủ cho mọi lần gửi lại hợp lý:

```sql
DELETE FROM idempotency_record WHERE created_at < now() - interval '7 days';
```

### Kiểm chứng: bắn 2 request cùng key cùng lúc

```java
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class TopUpIdempotencyTest {

    @Autowired TestRestTemplate rest;
    @Autowired WalletRepository walletRepo;
    @MockitoBean PaymentGateway gateway;            // giả lập cổng thanh toán chậm 1 giây

    @Test
    void haiRequestCungKey_cungLuc_chiTruTien1Lan_vaCungResponse() throws Exception {
        when(gateway.charge(any())).thenAnswer(inv -> { Thread.sleep(1_000); return ChargeResult.ok("CH-1"); });
        BigDecimal before = walletRepo.balanceOf(USER_ID);
        var key = UUID.randomUUID();

        try (var executor = Executors.newVirtualThreadPerTaskExecutor()) {
            var first = executor.submit(() -> topUp(key, 500_000));
            var second = executor.submit(() -> topUp(key, 500_000));
            var r1 = first.get();
            var r2 = second.get();

            assertThat(r1.getStatusCode().value()).isEqualTo(201);
            assertThat(r2.getStatusCode().value()).isEqualTo(201);
            assertThat(r1.getBody()).isEqualTo(r2.getBody());                // cùng topUpId
        }
        verify(gateway, times(1)).charge(any());
        assertThat(walletRepo.balanceOf(USER_ID)).isEqualByComparingTo(before.add(new BigDecimal("500000")));
    }

    @Test
    void dungLaiKey_voiSoTienKhac_tra422() { ... }
}
```

Trên log, request thứ hai có header `Idempotent-Replayed: true`. Đếm số response có header này cũng là một cách hay để biết client đang gửi lại nhiều đến mức nào.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Làm sao chống việc user bấm thanh toán 2 lần, hoặc client gửi lại request, mà bị trừ tiền 2 lần?"*

> "Disable nút bấm thì cần làm, nhưng không đủ. Nguồn trùng nguy hiểm nhất là client bị timeout rồi gửi lại, trong khi request đầu thật ra đã thành công. Server phải tự idempotent.
>
> Nếu nghiệp vụ có khóa tự nhiên, như mỗi đơn chỉ thanh toán một lần, thì em dùng unique constraint và `UPDATE ... WHERE status = 'PENDING'`. Nếu không có, như nạp tiền hay chuyển tiền, thì em dùng idempotency key. Client sinh UUID cho mỗi ý định của người dùng và gửi trong header `Idempotency-Key`, mọi lần gửi lại đều dùng lại key đó. Server lưu key theo cặp `user_id` và key, kèm hash của request và response, trong **cùng transaction** với việc nghiệp vụ. Gặp lại key thì trả lại đúng response cũ. Key bị dùng lại với body khác thì trả `422`. Hai request cùng key đến cùng lúc thì unique index bắt request sau chờ request đầu commit, rồi trả lại kết quả của request đầu.
>
> Khi gọi ra cổng thanh toán, em cũng truyền một mã giao dịch duy nhất để cổng tự chống trùng. Ở dự án trước, có khách bị trừ tiền 2 lần vì app timeout 10 giây rồi tự gửi lại, trong khi cổng thanh toán xử lý mất 12 giây. Sau khi thêm idempotency key, các lần gửi lại đều nhận lại đúng response cũ, và không còn ca trừ trùng nào."

---

## 6. Câu hỏi đào sâu

**"Lưu idempotency key trong Redis cho nhanh được không?"**

> Được, nếu chỉ dùng như một lớp lọc phía trước: `SET key value NX EX 86400` để chặn nhanh request trùng. Nhưng không nên dùng Redis làm nơi lưu **duy nhất**, vì Redis và database là 2 hệ thống không chung transaction. Ghi key vào Redis xong mà nghiệp vụ trong DB rollback, thì lần gửi lại bị chặn dù chưa có gì xảy ra. Ngược lại, DB commit xong mà ghi response vào Redis thất bại, thì lần gửi lại sẽ chạy lại nghiệp vụ.
>
> Lưu key trong cùng database với dữ liệu nghiệp vụ, cùng transaction, thì không có khoảng hở này. Câu `INSERT` theo khóa chính rất nhanh, thường không phải là điểm nghẽn.

**"Sao không dùng `PUT` với id do client sinh, vì `PUT` vốn đã idempotent?"**

> Đó là một cách hợp lệ: `PUT /api/wallet/top-ups/{topUpId}`, với `topUpId` là UUID do client sinh. Gọi lại thì server thấy id đã tồn tại và trả về bản ghi đó. Về bản chất, `topUpId` chính là idempotency key, chỉ là nằm trong URL thay vì header.
>
> Nhược điểm là ngữ nghĩa của `PUT` là "đặt tài nguyên này về đúng trạng thái này". Áp vào một hành động như trừ tiền thì hơi gượng, và gọi lại `PUT` với body khác theo đúng đặc tả nghĩa là *ghi đè*, trong khi mình muốn *từ chối*. Header `Idempotency-Key` với `POST` rõ ràng hơn và đang là cách các API thanh toán lớn dùng.

**"Client bị timeout, gửi lại, nhưng request đầu vẫn đang chạy. Server trả gì?"**

> Trong code ở bài, request sau chờ ở unique index cho đến khi request đầu commit, rồi nhận đúng response của request đầu. Client không cần làm gì thêm. Nếu nghiệp vụ được tách làm nhiều bước, có trạng thái `PENDING` giữa chừng, thì request sau gặp key đang `PENDING` và nhận `409 Conflict` kèm header `Retry-After`. Client chờ một lúc rồi gửi lại với **cùng key**, và đến lúc đó sẽ nhận được kết quả cuối cùng. Quan trọng nhất là client không được sinh key mới chỉ vì nhận `409` hay bị timeout.

---

## 7. Ghi nhớ nhanh

- Timeout **không có nghĩa là thất bại**: client gửi lại là đúng, nên **server phải idempotent**. Disable nút và rate limit không chặn được request gửi lại.
- `GET`, `PUT`, `DELETE` idempotent theo đặc tả HTTP. `POST` và `PATCH` thì không, mình phải tự làm.
- Có khóa tự nhiên thì dùng **unique constraint + `UPDATE` có điều kiện**. Không có thì dùng **`Idempotency-Key`** do client sinh cho mỗi ý định.
- Lưu key theo **`(user_id, key)`** + hash request + response, **cùng transaction** với nghiệp vụ. Key trùng thì trả lại response cũ. Body khác thì `422`. Đang xử lý thì chờ hoặc `409`.
- Gọi ra cổng thanh toán thì truyền **mã giao dịch duy nhất** xuống. Dọn bảng key sau khoảng 1–7 ngày.
