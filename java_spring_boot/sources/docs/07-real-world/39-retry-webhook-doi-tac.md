---
title: "Đối tác sập 2 tiếng, 4.000 webhook gửi đi mất trắng"
number: 39
read_time: 12
frequency: 3
level: Mid
description: "Retry 3 lần trong 3 giây không chịu được sự cố kéo dài hàng giờ. Lưu webhook vào bảng trước khi gửi, retry theo exponential backoff + jitter trong nhiều ngày, phân loại lỗi, tạm dừng endpoint hỏng, ký HMAC, và dead letter để gửi lại."
tags:
  - webhook
  - retry
  - api
  - postgresql
---

# Bài 39: Đối tác sập 2 tiếng, 4.000 webhook gửi đi mất trắng

> **Phần 7: Bài toán thực tế ở dự án** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.2+, Spring JDBC (`JdbcClient`), `RestClient`, PostgreSQL
>
> **Sau bài này bạn trả lời được:** Gửi webhook cho đối tác thế nào để không mất? Retry bao nhiêu lần, cách nhau bao lâu, lỗi nào thì retry? Exponential backoff và jitter là gì, vì sao cần cả hai?

---

## 1. Bối cảnh

Hệ thống bán hàng cho các shop đối tác. Mỗi khi đơn đổi trạng thái, mình gọi webhook về hệ thống của shop để họ cập nhật kho và báo cho khách.

Tối thứ Bảy, server của một shop lớn bị sập khoảng 2 tiếng. Thứ Hai họ gọi điện:

> "Từ 20h đến 22h thứ Bảy, chúng tôi không nhận được webhook nào. **Khoảng 4.000 đơn** bị lệch trạng thái, nhân viên phải đối chiếu tay cả ngày Chủ nhật. Bên anh không gửi lại sao?"

Code gửi webhook:

```java
@Component
@RequiredArgsConstructor
@Slf4j
public class WebhookSender {

    private final RestTemplate restTemplate;

    @Async
    @TransactionalEventListener
    public void on(OrderStatusChanged event) {
        String url = endpointOf(event.shopId());
        for (int attempt = 1; attempt <= 3; attempt++) {
            try {
                restTemplate.postForEntity(url, toPayload(event), Void.class);
                return;
            } catch (RestClientException e) {
                sleepQuietly(1_000);                           // chờ 1 giây rồi thử lại
            }
        }
        log.error("Gửi webhook thất bại sau 3 lần: shop={}, order={}", event.shopId(), event.orderId());
    }
}
```

Có retry, có chạy async, có log lỗi. Nhưng nhìn kỹ thì:

- Retry 3 lần trong khoảng 3 giây, trong khi sự cố của đối tác kéo dài 2 tiếng.
- Thất bại thì chỉ ghi log rồi thôi. Webhook chỉ tồn tại trong bộ nhớ, ngoài dòng log đó ra không còn gì để gửi lại.
- `RestTemplate` tạo bằng `new RestTemplate()` không đặt timeout. Lúc server đối tác treo (nhận kết nối mà không trả lời), thread của `@Async` cũng treo theo. Thread pool cạn, nên webhook của **các shop khác** cũng bị chậm theo.

Hai tiếng sau, đối tác sống lại, nhưng không có gì được gửi lại cho họ.

---

## 2. Vì sao xảy ra: thời gian retry không khớp với thời gian sự cố

Lỗi khi gọi sang hệ thống khác có nhiều "thang thời gian" khác nhau:

```
Chập chờn mạng         vài trăm ms – vài giây    ← retry trong bộ nhớ là đủ
Đối tác deploy/restart vài phút
Đối tác sập            vài giờ                   ← phải LƯU LẠI và gửi tiếp sau
Đối tác đổi URL, hỏng  vài ngày, hoặc mãi mãi    ← phải dừng, báo người xử lý
```

Retry 3 lần cách nhau 1 giây chỉ xử lý được dòng đầu tiên. Để chịu được những dòng sau, webhook phải được **lưu vào DB trước khi gửi**, và lịch retry phải kéo dài theo giờ, thậm chí theo ngày. Ví dụ, Stripe thử gửi lại một webhook trong tối đa 3 ngày, với khoảng cách tăng dần.

Không phải lỗi nào cũng nên retry:

| Kết quả | Ý nghĩa | Xử lý |
|---|---|---|
| `2xx` | Đã nhận | Xong |
| Timeout, connection refused, `5xx` | Lỗi tạm thời phía đối tác | Retry |
| `429 Too Many Requests` | Mình gửi quá nhanh | Retry, theo `Retry-After` nếu có |
| `408 Request Timeout` | Đối tác chờ request quá lâu | Retry |
| `400`, `401`, `403`, `404`, `410` | Sai dữ liệu, sai khóa, sai URL | Retry vô ích. Đánh dấu thất bại hẳn, báo đối tác |

Còn một chi tiết nữa: nếu mọi lần retry cách nhau **đúng** 1 phút, 2 phút, 4 phút, thì 4.000 webhook bị lỗi cùng lúc sẽ được retry **cùng lúc**. Đối tác vừa sống lại đã nhận ngay 4.000 request trong một giây, và có thể sập lại. Hiện tượng này gọi là **thundering herd**. Cách chữa là thêm **jitter**: cộng một khoảng ngẫu nhiên vào thời gian chờ để các lần retry rải ra.

Quy tắc rút ra: **webhook phải được lưu lại trước khi gửi, gửi bất đồng bộ với timeout ngắn, retry theo exponential backoff có jitter trong nhiều giờ, chỉ retry lỗi tạm thời, và có nơi chứa những webhook thất bại hẳn để gửi lại.**

---

## 3. Các cách làm

### Cách 1: Retry trong bộ nhớ (Spring Retry, Resilience4j)

Chính là code ban đầu, chỉ thay vòng `for` bằng thư viện. Chịu được lỗi vài giây. App restart, deploy hay sự cố dài là mất. Chỉ nên dùng như **lớp đầu**, kết hợp với một trong các cách sau.

### Cách 2: Bảng `webhook_delivery` + worker quét định kỳ (nên dùng mặc định)

Mỗi webhook là một dòng trong DB, được ghi **cùng transaction** với thay đổi nghiệp vụ, giống Outbox ở bài 34. Worker quét các dòng đến hạn để gửi:

```
Đổi trạng thái đơn ─┬─► UPDATE orders ...                    ┐ cùng một transaction
                    └─► INSERT webhook_delivery (PENDING)    ┘

Worker (mỗi 5 giây): lấy dòng PENDING có next_attempt_at <= now()
   ├─ 2xx                         → SUCCEEDED
   ├─ lỗi tạm thời, còn lượt      → PENDING, attempts + 1, next_attempt_at = now + backoff
   └─ lỗi vĩnh viễn / hết lượt    → DEAD (chờ người xử lý, có nút "gửi lại")
```

**Exponential backoff + jitter.** Thời gian chờ tăng gấp đôi sau mỗi lần thất bại, có giới hạn trên, cộng thêm một phần ngẫu nhiên:

```
delay = min(MAX_DELAY, BASE × 2^(lần thất bại - 1))
chờ thực tế = delay/2 + random(0, delay/2)          ← "equal jitter"

BASE = 30 giây, MAX_DELAY = 6 giờ, tối đa 20 lần:
sau lần 1 chờ ~15–30s, lần 2 ~30–60s, lần 3 ~1–2 phút, ... từ lần 11 trở đi ~3–6 giờ
→ tổng cộng retry trong khoảng 2 ngày
```

Có 2 kiểu jitter hay gặp. **Full jitter** (`random(0, delay)`) rải đều nhất nhưng có thể retry ngay lập tức. **Equal jitter** (một nửa cố định + một nửa ngẫu nhiên) vẫn rải đều mà đảm bảo khoảng cách tối thiểu. Với webhook gửi đối tác, equal jitter là lựa chọn an toàn.

**Không giữ transaction trong lúc gọi HTTP.** Worker cần khóa dòng để nhiều instance không gửi trùng, nhưng không được giữ khóa (và giữ connection) trong lúc chờ đối tác trả lời (bài 63). Cách làm: "giành" dòng bằng một câu `UPDATE` ngắn, gửi HTTP ở ngoài transaction, rồi ghi kết quả bằng một câu `UPDATE` ngắn khác:

```sql
UPDATE webhook_delivery
SET status = 'SENDING', locked_until = now() + interval '2 minutes'
WHERE id IN (
    SELECT id FROM webhook_delivery
    WHERE (status = 'PENDING' AND next_attempt_at <= now())
       OR (status = 'SENDING' AND locked_until < now())     -- instance trước chết giữa chừng
    ORDER BY next_attempt_at
    LIMIT 50
    FOR UPDATE SKIP LOCKED
)
RETURNING id, endpoint_id, url, event_id, payload, attempts;
```

Instance nào chết khi đang gửi thì dòng đó ở trạng thái `SENDING` quá `locked_until`, và sẽ được instance khác nhận lại. Nghĩa là **một webhook có thể được gửi nhiều hơn một lần**, nên phía đối tác phải chống trùng bằng `X-Webhook-Id` (xem phần hợp đồng bên dưới).

### Cách 3: Message queue có delay (RabbitMQ, Kafka retry topic)

Đẩy webhook vào queue, consumer gửi đi, lỗi thì đẩy sang queue chờ có TTL (RabbitMQ dùng dead-letter exchange + TTL, Kafka dùng các topic `-retry-1m`, `-retry-10m`...). Chịu được lưu lượng rất lớn và tách hẳn việc gửi webhook thành một service riêng. Đổi lại phải vận hành thêm broker, và khó trả lời câu hỏi kiểu *"webhook của đơn #981 đang ở đâu?"* hơn là một câu `SELECT`.

### Cách 4: Tạm dừng endpoint hỏng (circuit breaker theo đối tác)

Một đối tác chết 2 ngày thì mỗi 5 giây worker lại lấy webhook của họ ra gửi, chờ timeout, rồi xếp lịch lại. Việc này tốn thread và làm chậm webhook của các đối tác khác. Theo dõi số lần thất bại liên tiếp **theo từng endpoint**:

- Thất bại liên tiếp quá ngưỡng (ví dụ 20 lần): đánh dấu endpoint `paused_until = now + 10 phút`. Webhook mới của họ vẫn được lưu nhưng chưa gửi.
- Hết thời gian tạm dừng thì gửi thử **một** webhook. Thành công thì mở lại, thất bại thì tăng thời gian tạm dừng.
- Hỏng quá vài ngày: tắt endpoint và gửi email cho đối tác.

### Hợp đồng webhook: những gì gửi kèm để đối tác xử lý đúng

Retry đúng mới là một nửa. Nửa còn lại là để đối tác **nhận** đúng:

- **`X-Webhook-Id`**: id duy nhất của event. Mình có thể gửi trùng (at-least-once), đối tác dùng id này để bỏ qua bản trùng.
- **Chữ ký HMAC**: `X-Webhook-Signature: sha256=<HMAC(secret, timestamp + "." + body)>` kèm `X-Webhook-Timestamp`. Đối tác kiểm tra để biết request đúng là từ mình, và từ chối request có timestamp quá cũ (chống replay).
- **Không hứa giữ thứ tự**: retry làm webhook cũ có thể đến sau webhook mới. Payload mang `occurred_at` hoặc `version` để đối tác bỏ qua bản cũ (giống bài 38).
- **Khuyên đối tác trả `2xx` ngay** rồi mới xử lý bất đồng bộ phía họ, để không bị timeout.
- **API để kéo lại**: `GET /events?since=...` cho đối tác tự lấy lại các event bị lỡ, thay vì chờ mình gửi lại.

### So sánh các cách làm

| Cách làm | Ưu điểm | Nhược điểm | Khi nào chọn |
|---|---|---|---|
| Retry trong bộ nhớ | Đơn giản, retry nhanh | Mất khi restart hoặc sự cố dài | Chỉ làm lớp đầu cho lỗi chập chờn |
| **Bảng `webhook_delivery` + worker** | Không mất, tra cứu bằng SQL, gửi lại dễ, dùng DB có sẵn | Phải tự viết worker, phải dọn bảng | Mặc định cho đa số hệ thống, đến vài triệu webhook mỗi ngày |
| Queue có delay (RabbitMQ/Kafka) | Chịu tải lớn, tách thành service riêng | Thêm hạ tầng, khó tra cứu trạng thái từng webhook | Lưu lượng rất lớn, đã có sẵn broker |
| Dịch vụ webhook bên ngoài | Có sẵn retry, dashboard, ký HMAC, cổng cho đối tác | Tốn phí, phụ thuộc bên thứ ba | Webhook là tính năng chính của sản phẩm, team nhỏ |
| + Tạm dừng theo endpoint | Một đối tác hỏng không kéo chậm đối tác khác | Thêm trạng thái phải quản lý | Nên có khi số đối tác lớn |

---

## 4. Code sau khi sửa

```sql
CREATE TABLE webhook_delivery (
    id              BIGSERIAL    PRIMARY KEY,
    endpoint_id     BIGINT       NOT NULL REFERENCES webhook_endpoint(id),
    url             TEXT         NOT NULL,
    event_id        UUID         NOT NULL UNIQUE,
    payload         JSONB        NOT NULL,
    status          VARCHAR(16)  NOT NULL DEFAULT 'PENDING',   -- PENDING, SENDING, SUCCEEDED, DEAD
    attempts        INT          NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ  NOT NULL DEFAULT now(),
    locked_until    TIMESTAMPTZ,
    last_error      TEXT,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX idx_webhook_due ON webhook_delivery (next_attempt_at) WHERE status IN ('PENDING', 'SENDING');
```

Ghi webhook cùng transaction với thay đổi nghiệp vụ:

```java
@Transactional
public void markShipped(long orderId, String trackingCode) {
    Order order = orderRepo.findById(orderId).orElseThrow();
    order.ship(trackingCode);
    webhookOutbox.enqueue(order.getShopId(), new OrderStatusChanged(UUID.randomUUID(), order));   // INSERT
}
```

Worker:

```java
@Component
@RequiredArgsConstructor
@Slf4j
public class WebhookDispatcher {

    private static final int MAX_ATTEMPTS = 20;
    private static final Duration BASE = Duration.ofSeconds(30);
    private static final Duration MAX_DELAY = Duration.ofHours(6);

    private final JdbcClient jdbc;
    private final RestClient webhookRestClient;        // timeout: connect 2s, read 10s
    private final WebhookSigner signer;

    @Scheduled(fixedDelay = 5_000)
    public void dispatch() {
        for (WebhookTask task : claimDueTasks(50)) {
            deliver(task);                              // gửi ngoài transaction
        }
    }

    private void deliver(WebhookTask t) {
        try {
            String timestamp = String.valueOf(Instant.now().getEpochSecond());
            webhookRestClient.post().uri(t.url())
                    .contentType(MediaType.APPLICATION_JSON)
                    .header("X-Webhook-Id", t.eventId().toString())
                    .header("X-Webhook-Timestamp", timestamp)
                    .header("X-Webhook-Signature", "sha256=" + signer.sign(t.endpointId(), timestamp, t.payload()))
                    .body(t.payload())
                    .retrieve()
                    .toBodilessEntity();
            markSucceeded(t.id());
        } catch (RestClientResponseException e) {                     // đối tác trả về 4xx/5xx
            int code = e.getStatusCode().value();
            boolean retryable = code == 408 || code == 429 || code >= 500;
            Duration retryAfter = parseRetryAfter(e.getResponseHeaders());   // có thể null
            fail(t, "HTTP " + code, retryable, retryAfter);
        } catch (ResourceAccessException e) {                         // timeout, connection refused
            fail(t, e.getMessage(), true, null);
        }
    }

    private void fail(WebhookTask t, String error, boolean retryable, Duration retryAfter) {
        int attempts = t.attempts() + 1;
        if (!retryable || attempts >= MAX_ATTEMPTS) {
            markDead(t.id(), attempts, error);
            log.warn("Webhook {} chuyển DEAD sau {} lần: {}", t.eventId(), attempts, error);
            return;
        }
        Duration delay = retryAfter != null ? retryAfter : backoff(attempts);
        markRetry(t.id(), attempts, error, Instant.now().plus(delay));
    }

    static Duration backoff(int attempt) {
        long exp = BASE.toSeconds() << Math.min(attempt - 1, 20);     // 30s, 60s, 120s...
        long capped = Math.min(exp, MAX_DELAY.toSeconds());
        long half = capped / 2;
        return Duration.ofSeconds(half + ThreadLocalRandom.current().nextLong(half + 1));   // equal jitter
    }

    private List<WebhookTask> claimDueTasks(int limit) {
        return jdbc.sql("""
                UPDATE webhook_delivery
                SET status = 'SENDING', locked_until = now() + interval '2 minutes'
                WHERE id IN (
                    SELECT id FROM webhook_delivery
                    WHERE (status = 'PENDING' AND next_attempt_at <= now())
                       OR (status = 'SENDING' AND locked_until < now())
                    ORDER BY next_attempt_at
                    LIMIT :limit
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING id, endpoint_id, url, event_id, payload::text AS payload, attempts
                """)
                .param("limit", limit)
                .query((rs, n) -> new WebhookTask(rs.getLong("id"), rs.getLong("endpoint_id"),
                        rs.getString("url"), rs.getObject("event_id", UUID.class),
                        rs.getString("payload"), rs.getInt("attempts")))
                .list();
    }

    private void markRetry(long id, int attempts, String error, Instant nextAt) {
        jdbc.sql("""
                UPDATE webhook_delivery
                SET status = 'PENDING', attempts = :attempts, last_error = :error,
                    next_attempt_at = :nextAt, locked_until = NULL
                WHERE id = :id
                """)
                .param("attempts", attempts).param("error", error)
                .param("nextAt", Timestamp.from(nextAt)).param("id", id)
                .update();
    }
    // markSucceeded, markDead tương tự; parseRetryAfter đọc header Retry-After (số giây)
}
```

Ký HMAC:

```java
@Component
@RequiredArgsConstructor
class WebhookSigner {

    private final WebhookSecretStore secrets;       // mỗi endpoint một secret riêng, không lưu dạng plain text trong log

    String sign(long endpointId, String timestamp, String body) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secrets.secretOf(endpointId), "HmacSHA256"));
            byte[] digest = mac.doFinal((timestamp + "." + body).getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }
}
```

Một vài điểm:

- Mỗi câu SQL trong worker chạy riêng (auto-commit), không có `@Transactional` bao quanh cả vòng gửi, nên không giữ connection trong lúc chờ đối tác.
- `RestClientResponseException` là lớp cha của các exception mà `RestClient` ném ra khi gặp `4xx`/`5xx`. Lỗi mạng và timeout thì là `ResourceAccessException`.
- Phần tạm dừng theo endpoint (cách 4) lược bỏ cho gọn: thêm cột `consecutive_failures` và `paused_until` vào `webhook_endpoint`, và lọc `paused_until` trong câu chọn việc.

### Kiểm chứng: giả lập đối tác chết rồi sống lại

Dùng WireMock đóng vai đối tác: trả `503` cho 3 lần đầu, rồi `200`.

```java
@Test
void doiTacLoi3Lan_thiGuiThanhCongOLanThu4() {
    stubFor(post("/hook").inScenario("outage")
            .whenScenarioStateIs(STARTED).willReturn(serviceUnavailable()).willSetStateTo("fail-1"));
    stubFor(post("/hook").inScenario("outage")
            .whenScenarioStateIs("fail-1").willReturn(serviceUnavailable()).willSetStateTo("fail-2"));
    stubFor(post("/hook").inScenario("outage")
            .whenScenarioStateIs("fail-2").willReturn(serviceUnavailable()).willSetStateTo("up"));
    stubFor(post("/hook").inScenario("outage")
            .whenScenarioStateIs("up").willReturn(ok()));

    long id = givenWebhook("http://localhost:" + wiremockPort + "/hook");

    for (int i = 0; i < 4; i++) {
        makeDueNow(id);                     // UPDATE next_attempt_at = now(), để test không phải chờ backoff
        dispatcher.dispatch();
    }

    assertThat(statusOf(id)).isEqualTo("SUCCEEDED");
    verify(4, postRequestedFor(urlEqualTo("/hook")).withHeader("X-Webhook-Id", matching(".+")));
}

@Test
void loi404_khongRetry_chuyenDeadNgay() { ... }

@Test
void backoff_tangDan_vaCoJitter() {
    assertThat(WebhookDispatcher.backoff(1)).isBetween(Duration.ofSeconds(15), Duration.ofSeconds(30));
    assertThat(WebhookDispatcher.backoff(20)).isBetween(Duration.ofHours(3), Duration.ofHours(6));
}
```

Ở production, cần 3 chỉ số và cảnh báo đi kèm:

```sql
-- Hàng đợi có đang dồn không: số webhook chờ và tuổi của webhook cũ nhất
SELECT count(*), now() - min(created_at) AS oldest
FROM webhook_delivery WHERE status IN ('PENDING', 'SENDING');

-- Đối tác nào đang có vấn đề
SELECT endpoint_id, count(*) FROM webhook_delivery
WHERE status = 'DEAD' AND created_at > now() - interval '1 day'
GROUP BY endpoint_id;
```

Dọn bảng định kỳ: xóa các dòng `SUCCEEDED` cũ hơn khoảng 30 ngày, giữ `DEAD` lâu hơn để còn tra cứu.

---

## Câu chuyện STAR mẫu

> Thay bằng số liệu và bối cảnh dự án của bạn.

- **Situation:** Hệ thống gửi webhook trạng thái đơn cho khoảng 300 shop đối tác. Một shop lớn bị sập 2 tiếng, mất khoảng 4.000 webhook vì code chỉ retry 3 lần trong 3 giây rồi ghi log. Trong lúc đó, thread gửi webhook bị treo vì không đặt timeout, làm chậm webhook của cả các shop khác.
- **Task:** Em được giao làm lại cơ chế gửi webhook sao cho không mất khi đối tác gặp sự cố, và một đối tác hỏng không ảnh hưởng tới đối tác khác.
- **Action:** Em lưu webhook vào bảng `webhook_delivery` trong cùng transaction với thay đổi trạng thái đơn, viết worker chọn việc bằng `FOR UPDATE SKIP LOCKED` và gửi HTTP ngoài transaction, retry theo exponential backoff có jitter trong khoảng 2 ngày, và chỉ retry lỗi tạm thời. Em đặt timeout 2 giây khi kết nối, 10 giây khi đọc, thêm cơ chế tạm dừng theo endpoint, ký HMAC kèm `X-Webhook-Id` để đối tác chống trùng, và làm trang để CSKH gửi lại các webhook `DEAD`.
- **Result:** Lần sau một đối tác sập khoảng 5 tiếng, toàn bộ webhook được gửi bù trong khoảng 20 phút sau khi họ sống lại, rải đều chứ không dồn một lúc. Webhook của các đối tác khác không bị chậm. Không còn ticket nào kiểu "không nhận được webhook".

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Bạn gửi webhook hoặc gọi API đối tác, đối tác hay lỗi. Bạn thiết kế retry thế nào?"*

> "Em bắt đầu từ câu hỏi lỗi kéo dài bao lâu. Lỗi vài giây thì retry trong bộ nhớ là đủ. Nhưng đối tác sập vài giờ thì retry trong bộ nhớ sẽ mất hết khi hết lượt hoặc khi app restart. Nên với webhook, em lưu vào bảng trong cùng transaction với thay đổi nghiệp vụ, giống outbox, rồi có worker gửi đi.
>
> Lịch retry là exponential backoff có giới hạn trên, cộng jitter. Backoff để không dồn dập vào đối tác đang lỗi, jitter để hàng nghìn webhook lỗi cùng lúc không retry cùng lúc khi đối tác vừa sống lại. Em chỉ retry lỗi tạm thời như timeout, `5xx`, `429`, `408`. Lỗi `4xx` khác thì chuyển sang trạng thái thất bại luôn. Hết lượt retry thì cũng chuyển vào trạng thái đó, có cảnh báo và có nút gửi lại.
>
> Thêm vài thứ nữa: timeout ngắn, worker không giữ transaction trong lúc gọi HTTP, tạm dừng theo từng endpoint để một đối tác hỏng không kéo chậm đối tác khác, và gửi kèm `X-Webhook-Id` cùng chữ ký HMAC, vì at-least-once nghĩa là đối tác có thể nhận trùng.
>
> Ở dự án trước, một shop sập 2 tiếng làm mất 4.000 webhook. Sau khi làm lại theo cách này, lần sau một shop sập 5 tiếng thì mọi webhook được gửi bù trong khoảng 20 phút sau khi họ sống lại."

---

## 6. Câu hỏi đào sâu

**"Retry bao nhiêu lần là đủ? Có công thức nào không?"**

> Không có con số chung. Em tính ngược từ 2 câu hỏi: đối tác có thể chết lâu nhất bao lâu mà mình vẫn nên gửi bù, và sau bao lâu thì dữ liệu cũ không còn giá trị. Với trạng thái đơn hàng, gửi bù trong 2–3 ngày vẫn có ích, nên em chọn khoảng 20 lần với giới hạn 6 tiếng mỗi lần, tổng cộng khoảng 2 ngày. Với OTP hay thông báo "tài xế sắp đến" thì sau vài phút đã vô nghĩa, nên retry ngắn rồi bỏ. Quá thời hạn thì chuyển sang trạng thái thất bại, và đối tác vẫn có API `GET /events?since=` để tự kéo lại.

**"Vì sao không retry khi đối tác trả `4xx`? `401` có thể do đối tác đang đổi khóa mà?"**

> Phần lớn `4xx` nghĩa là request của mình sai theo cách mà gửi lại y nguyên cũng không sửa được: payload sai, URL không còn, khóa không đúng. Retry 20 lần chỉ tốn tài nguyên và làm rối log của đối tác. Riêng `408` và `429` là lỗi tạm thời theo đúng nghĩa của HTTP, nên vẫn retry.
>
> Trường hợp `401` do đối tác đang xoay vòng khóa là có thật. Nhưng cách đúng là chuyển webhook vào trạng thái thất bại, báo cho đối tác, rồi gửi lại cả loạt sau khi họ sửa xong. Đoán rằng lỗi sẽ tự hết rồi retry tiếp thì không phải cách tốt. Một số hệ thống chọn retry cả `4xx` với số lần ít hơn. Điều quan trọng là quyết định có chủ đích và ghi rõ trong tài liệu webhook cho đối tác.

**"Phía nhận webhook (ví dụ nhận callback từ cổng thanh toán) thì cần làm gì?"**

> Làm ngược lại những gì mình yêu cầu đối tác. Đầu tiên là kiểm tra chữ ký trước khi tin bất cứ thứ gì trong payload, so sánh bằng `MessageDigest.isEqual` để tránh tấn công dựa trên thời gian so sánh. Tiếp theo là chống trùng bằng id của event, vì bên gửi cũng at-least-once. Sau đó lưu event vào DB rồi trả `200` ngay, xử lý nghiệp vụ bất đồng bộ, để không bị timeout và không bị bên kia retry vô ích. Cuối cùng là không tin thứ tự: dựa vào trạng thái hoặc version, và khi cần thì gọi API của họ để lấy trạng thái mới nhất thay vì tin vào payload.

---

## 7. Ghi nhớ nhanh

- Retry trong bộ nhớ chỉ chịu được lỗi vài giây. Webhook phải được **lưu vào DB trước khi gửi** (cùng transaction với nghiệp vụ), worker gửi sau.
- **Exponential backoff + jitter**: backoff để không dồn dập, jitter để tránh **thundering herd** khi đối tác sống lại. Retry kéo dài theo giờ hoặc ngày.
- Chỉ retry **lỗi tạm thời**: timeout, `5xx`, `429` (theo `Retry-After`), `408`. Các `4xx` khác → **DEAD** + cảnh báo + nút gửi lại.
- Worker: giành việc bằng `UPDATE ... FOR UPDATE SKIP LOCKED ... RETURNING`, **gửi HTTP ngoài transaction**, timeout ngắn, tạm dừng theo từng endpoint.
- At-least-once → gửi kèm **`X-Webhook-Id`** để đối tác chống trùng, **chữ ký HMAC** + timestamp, và không hứa giữ thứ tự.
