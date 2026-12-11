---
title: "Một API bên ngoài bị treo, cả hệ thống sập theo"
number: 25
read_time: 12
frequency: 5
level: Mid–Senior
description: "Không đặt timeout thì một API bên thứ ba bị treo có thể giữ hết 200 thread của Tomcat. Cách dùng timeout, retry, circuit breaker, bulkhead và fallback với Resilience4j, thứ tự đặt chúng, những cái bẫy hay gặp, và vì sao Virtual Threads không thay được chúng."
tags:
  - api
  - resilience
  - resilience4j
  - spring
---

# Bài 25: Một API bên ngoài bị treo, cả hệ thống sập theo

> **Phần 4: Thiết kế API** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.2+, `RestClient`, Resilience4j 2.x
>
> **Sau bài này bạn trả lời được:** Một service phụ thuộc bị chậm thì làm sao không kéo sập cả hệ thống? Circuit breaker hoạt động thế nào? Timeout, retry, bulkhead, fallback kết hợp ra sao?

---

## 1. Bối cảnh

Trang thanh toán hiển thị phí ship của từng hãng. Phí của Ahamove phải gọi API báo giá của họ (bài 52). 19h tối thứ Sáu, giờ cao điểm đặt hàng:

```
19:02  Ahamove API: bắt đầu nhận kết nối nhưng không trả lời
19:03  p99 /api/v1/checkout/quote   300ms → 60.000ms+
19:04  p99 /api/v1/products         80ms  → timeout     ← API này không hề gọi Ahamove
19:04  Kubernetes: Liveness probe failed: Get "http://10.0.3.17:8080/actuator/health/liveness": context deadline exceeded
19:05  Pod bị restart, lên lại, 40 giây sau lại treo. Lặp lại trên cả 4 pod.
19:31  Ahamove phục hồi. Hệ thống tự hồi phục theo.
```

Gần 30 phút, **toàn bộ** website không dùng được: xem sản phẩm, đăng nhập, xem đơn hàng. Chỉ vì một hãng ship mà phần lớn khách không chọn.

Thread dump lúc 19:04 có 200 thread của Tomcat, gần như tất cả đều đứng ở cùng một chỗ:

```
"http-nio-8080-exec-187" #245 daemon prio=5 os_prio=0 ... runnable
   java.lang.Thread.State: RUNNABLE
        at sun.nio.ch.Net.poll(Native Method)
        at sun.nio.ch.NioSocketImpl.park(NioSocketImpl.java)
        at sun.nio.ch.NioSocketImpl.implRead(NioSocketImpl.java)
        ...
        at org.springframework.web.client.RestTemplate.doExecute(RestTemplate.java)
        at com.shop.shipping.AhamoveClient.quote(AhamoveClient.java)
```

Code của client:

```java
@Component
public class AhamoveClient {

    private final RestTemplate restTemplate = new RestTemplate();     // không cấu hình gì

    public BigDecimal quote(ShipmentQuote q) {
        return restTemplate.postForObject(AHAMOVE_URL + "/v1/quotes", toRequest(q), AhamoveQuote.class).fee();
    }
}
```

---

## 2. Vì sao xảy ra: chậm còn tệ hơn chết

`new RestTemplate()` dùng `SimpleClientHttpRequestFactory`, mặc định **không có timeout**: chờ kết nối mãi mãi, chờ dữ liệu mãi mãi. Nếu Ahamove **chết hẳn** (từ chối kết nối) thì lỗi trả về ngay trong vài mili giây. Nhưng Ahamove **treo**: nhận kết nối rồi không trả lời. Mỗi request gọi sang đó giữ một thread của Tomcat **vô thời hạn**.

Tính theo định luật Little: số request đang xử lý đồng thời = tốc độ request đến × thời gian xử lý mỗi request.

```
Bình thường:  ~60 request báo giá/giây × 0,3 giây  = ~18 thread bận
Ahamove treo: ~60 request báo giá/giây × ∞         = hết 200 thread của Tomcat sau khoảng 3–4 giây

Tomcat (200 thread)
 ├─ 200 thread: chờ Ahamove ███████████████████████████████████████████
 └─   0 thread: cho /products, /login, /orders, và cả /actuator/health/liveness
```

Thread là tài nguyên **dùng chung** của mọi endpoint. Một phụ thuộc chậm chiếm hết thì mọi endpoint khác cùng chết. Liveness probe cũng không được trả lời, nên Kubernetes restart pod. Pod mới lên thì lại đầy thread chỉ sau vài giây. Lỗi lan từ một hãng ship ra cả hệ thống, gọi là **cascading failure**.

Quy tắc rút ra: **mọi lời gọi ra ngoài phải có timeout, và một phụ thuộc đang hỏng không được phép chiếm hết tài nguyên dùng chung. Phụ thuộc đang hỏng thì ngắt nhanh và có phương án dự phòng.**

---

## 3. Các lớp bảo vệ

### Lớp 1: Timeout (bắt buộc, không có ngoại lệ)

Hai loại timeout cần đặt cho mọi HTTP client:

- **Connect timeout**: thời gian chờ thiết lập kết nối TCP. Thường 1–3 giây là đủ.
- **Read timeout**: thời gian chờ dữ liệu trả về. Đặt theo p99 của phụ thuộc cộng thêm một khoảng dư, và **nằm trong ngân sách thời gian** của request gốc. Trang thanh toán mà khách chịu chờ tối đa 3 giây thì không thể cho một API báo giá chờ 10 giây.

```java
@Bean
RestClient ahamoveRestClient(RestClient.Builder builder, AhamoveProperties props) {
    var httpClient = HttpClient.newBuilder()
            .connectTimeout(Duration.ofSeconds(1))
            .build();
    var factory = new JdkClientHttpRequestFactory(httpClient);
    factory.setReadTimeout(Duration.ofSeconds(2));
    return builder.baseUrl(props.baseUrl()).requestFactory(factory).build();
}
```

Chỉ riêng lớp này đã giảm sự cố từ "sập 30 phút" xuống "trang thanh toán chậm thêm 2 giây". Thread không còn bị giữ vô thời hạn, nhưng 60 req/s × 2 giây vẫn là khoảng 120 thread bị giữ, gần một nửa số thread của Tomcat. Đó là lý do cần thêm các lớp sau.

### Lớp 2: Circuit breaker, ngừng gọi khi biết chắc sẽ lỗi

Khi Ahamove đang treo, mỗi lần gọi đều phải chờ đủ 2 giây mới biết là lỗi. Circuit breaker theo dõi kết quả các lần gọi gần nhất, và khi tỉ lệ lỗi hoặc tỉ lệ gọi chậm vượt ngưỡng thì **ngắt mạch**: các lần gọi tiếp theo bị từ chối **ngay lập tức**, không gửi sang Ahamove nữa.

```
              tỉ lệ lỗi hoặc chậm ≥ ngưỡng
   CLOSED ─────────────────────────────────► OPEN
 (gọi bình                                (từ chối ngay, ném
   thường)                                 CallNotPermittedException)
      ▲                                        │
      │ các lần thử thành công                 │ hết waitDurationInOpenState
      │                                        ▼
      └──────────────────────────────────  HALF_OPEN
                 các lần thử lỗi ─────────►  (cho vài lần gọi thử đi qua)
                 → quay lại OPEN
```

Các tham số quan trọng của Resilience4j:

| Tham số | Ý nghĩa | Mặc định | Trong bài |
|---|---|---|---|
| `slidingWindowSize` | Xét bao nhiêu lần gọi gần nhất | 100 | 20 |
| `minimumNumberOfCalls` | Cần tối thiểu bao nhiêu lần gọi mới bắt đầu tính tỉ lệ | 100 | 10 |
| `failureRateThreshold` | Tỉ lệ lỗi (%) để ngắt | 50 | 50 |
| `slowCallDurationThreshold` | Lần gọi lâu hơn ngưỡng này thì tính là chậm | **60 giây** | 1 giây |
| `slowCallRateThreshold` | Tỉ lệ gọi chậm (%) để ngắt | 100 | 50 |
| `waitDurationInOpenState` | Ngắt bao lâu rồi mới cho gọi thử | 60 giây | 30 giây |
| `permittedNumberOfCallsInHalfOpenState` | Số lần gọi thử ở trạng thái HALF_OPEN | 10 | 3 |

> Để ý giá trị mặc định của `slowCallDurationThreshold` là 60 giây. Với kiểu sự cố "treo mà không lỗi" như trong bài, nếu không đặt lại tham số này thì circuit breaker chỉ ngắt khi đủ nhiều lần gọi bị **timeout** (tính là lỗi). Đặt ngưỡng gọi chậm thấp hơn read timeout giúp ngắt **sớm hơn**, ngay khi phụ thuộc bắt đầu chậm dần.

### Lớp 3: Bulkhead, giới hạn số lời gọi đồng thời

Tên gọi lấy từ vách ngăn trong thân tàu: một khoang thủng thì nước không tràn sang khoang khác. Bulkhead giới hạn **số lời gọi đồng thời** tới một phụ thuộc. Ví dụ tối đa 20 lời gọi tới Ahamove cùng lúc, lời gọi thứ 21 bị từ chối ngay. Dù Ahamove chậm đến đâu và circuit breaker chưa kịp ngắt, cũng chỉ có tối đa 20 thread bị giữ, 180 thread còn lại vẫn phục vụ các endpoint khác.

Circuit breaker cần **thời gian** để nhận ra phụ thuộc đang hỏng. Bulkhead bảo vệ **ngay từ lời gọi đầu tiên**. Hai cái bổ sung cho nhau.

### Lớp 4: Retry, cẩn thận

Retry giúp vượt qua lỗi chập chờn: một gói tin bị mất, một pod của đối tác vừa restart. Nhưng retry cũng **nhân lưu lượng lên**: phụ thuộc đang quá tải mà bị retry thì càng quá tải hơn. Nếu có 3 tầng service và tầng nào cũng retry 3 lần, một request của người dùng có thể thành 3 × 3 × 3 = 27 request ở tầng cuối (retry storm). Nguyên tắc:

- Chỉ retry lời gọi **idempotent** (báo giá thì được, trừ tiền thì phải có idempotency key, bài 22).
- Chỉ retry **lỗi tạm thời** (lỗi mạng, `502`, `503`, `504`). Không retry `4xx`, và **không** retry khi circuit breaker đang ngắt hay bulkhead đang đầy.
- Ít lần (1–2 lần), có backoff, và tổng thời gian vẫn nằm trong ngân sách thời gian của request gốc.
- Chỉ retry ở **một tầng**, thường là tầng gần phụ thuộc nhất.

### Lớp 5: Fallback, có câu trả lời thay thế

Khi phụ thuộc không dùng được, trả về gì cho người dùng? Câu trả lời là quyết định **nghiệp vụ**, không phải kỹ thuật:

- Giá báo gần nhất trong cache (Ahamove báo giá cho tuyến này 5 phút trước, chênh lệch không đáng kể).
- Giá ước tính từ bảng giá tĩnh, kèm ghi chú "phí có thể thay đổi".
- Ẩn lựa chọn Ahamove, cho khách chọn hãng khác.

Không phải phụ thuộc nào cũng có fallback. Cổng thanh toán hỏng thì không thể "giả vờ thanh toán thành công". Lúc đó fallback là báo lỗi rõ ràng và nhanh, để khách biết thử lại sau, thay vì để khách chờ 60 giây.

### Thứ tự các lớp

Khi dùng annotation của Resilience4j trên cùng một method, thứ tự mặc định từ ngoài vào trong là:

```
Retry ( CircuitBreaker ( RateLimiter ( TimeLimiter ( Bulkhead ( method ) ) ) ) )
```

Retry ở ngoài cùng, nên mỗi lần thử lại đều đi qua circuit breaker và bulkhead, và mỗi lần đó đều được circuit breaker tính vào thống kê. Đây là thứ tự hợp lý, ít khi cần đổi. `TimeLimiter` chỉ áp dụng cho method trả về kiểu bất đồng bộ (`CompletableFuture`). Với `RestClient` gọi đồng bộ thì timeout nằm ở HTTP client như lớp 1.

> **Bẫy fallback:** nếu đặt `fallbackMethod` ở `@CircuitBreaker`, mọi lỗi đã được thay bằng giá trị fallback **trước khi** tới `@Retry` ở bên ngoài. Retry thấy "thành công" nên không bao giờ thử lại. Chỉ đặt fallback ở **lớp ngoài cùng** đang dùng.

### So sánh các lớp

| Lớp | Bảo vệ khỏi | Rủi ro nếu dùng sai | Bắt buộc? |
|---|---|---|---|
| Timeout | Thread bị giữ vô thời hạn | Đặt quá dài: vẫn giữ thread lâu. Quá ngắn: lỗi giả khi phụ thuộc chỉ hơi chậm | **Luôn luôn** |
| Circuit breaker | Liên tục gọi vào một phụ thuộc đã chết, tốn thời gian chờ | Ngưỡng sai: ngắt vô cớ, hoặc không bao giờ ngắt | Với mọi phụ thuộc quan trọng ngoài hệ thống |
| Bulkhead | Một phụ thuộc chậm chiếm hết thread hoặc connection | Giới hạn quá thấp: từ chối cả khi phụ thuộc vẫn khỏe | Khi nhiều endpoint dùng chung thread pool |
| Retry | Lỗi chập chờn ngắn | Retry storm, trừ tiền 2 lần nếu không idempotent | Chỉ với lời gọi idempotent |
| Fallback | Người dùng nhận lỗi trắng | Fallback che lỗi: dữ liệu sai mà không ai biết | Khi nghiệp vụ có phương án thay thế |

---

## 4. Code sau khi sửa

```xml
<dependency>
    <groupId>io.github.resilience4j</groupId>
    <artifactId>resilience4j-spring-boot3</artifactId>
    <version>${resilience4j.version}</version>
</dependency>
<dependency>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-aop</artifactId>
</dependency>
```

```yaml
resilience4j:
  circuitbreaker:
    instances:
      ahamove:
        sliding-window-type: COUNT_BASED
        sliding-window-size: 20
        minimum-number-of-calls: 10
        failure-rate-threshold: 50
        slow-call-duration-threshold: 1s       # thấp hơn read timeout 2s
        slow-call-rate-threshold: 50
        wait-duration-in-open-state: 30s
        permitted-number-of-calls-in-half-open-state: 3
  bulkhead:
    instances:
      ahamove:
        max-concurrent-calls: 20
        max-wait-duration: 0                   # đầy thì từ chối ngay, không xếp hàng
  retry:
    instances:
      ahamove:
        max-attempts: 2                        # 1 lần gọi + 1 lần thử lại
        wait-duration: 200ms
        retry-exceptions:
          - org.springframework.web.client.ResourceAccessException      # lỗi mạng, timeout
          - org.springframework.web.client.HttpServerErrorException     # 5xx
        ignore-exceptions:
          - io.github.resilience4j.circuitbreaker.CallNotPermittedException
          - io.github.resilience4j.bulkhead.BulkheadFullException

management:
  server:
    port: 8081                                 # actuator chạy trên port riêng
```

```java
@Component
@RequiredArgsConstructor
@Slf4j
public class AhamoveClient {

    private final RestClient ahamoveRestClient;              // có timeout, xem lớp 1
    private final QuoteCache quoteCache;                     // giá gần nhất theo tuyến, giữ 30 phút
    private final StaticRateTable staticRates;               // bảng giá ước tính

    @Retry(name = "ahamove", fallbackMethod = "fallbackQuote")   // fallback ở lớp ngoài cùng
    @CircuitBreaker(name = "ahamove")
    @Bulkhead(name = "ahamove")
    public Quote quote(ShipmentQuote q) {
        AhamoveQuote res = ahamoveRestClient.post().uri("/v1/quotes")
                .body(toRequest(q))
                .retrieve()
                .body(AhamoveQuote.class);
        quoteCache.put(q.route(), res.fee());
        return Quote.exact(res.fee());
    }

    private Quote fallbackQuote(ShipmentQuote q, Throwable t) {
        log.warn("Ahamove quote fallback ({}): {}", t.getClass().getSimpleName(), t.getMessage());
        return quoteCache.get(q.route())
                .map(Quote::cached)                                       // giá báo gần nhất
                .orElseGet(() -> Quote.estimated(staticRates.estimate(q)));  // giá ước tính, hiển thị "phí có thể thay đổi"
    }
}
```

`Quote` có một cờ cho biết giá là chính xác, lấy từ cache hay chỉ là ước tính. Lúc khách đặt hàng với giá không chính xác, hệ thống báo giá lại một lần nữa trước khi xác nhận. Đó là quyết định của team nghiệp vụ, không phải của code.

Actuator chạy trên port riêng `8081` để liveness probe dùng thread pool riêng, không bị kẹt chung với các request nghiệp vụ. Liveness của Spring Boot mặc định **không** kiểm tra các phụ thuộc bên ngoài, và cũng không nên kiểm tra: Ahamove chết thì pod của mình không có lý do gì để bị restart.

Một lưu ý về health: nếu bật health indicator của Resilience4j (`register-health-indicator: true` cho một instance), mạch ngắt có thể làm `/actuator/health` báo `DOWN`. Đừng để probe của Kubernetes trỏ vào `/actuator/health` chung. Hãy dùng đúng nhóm `/actuator/health/liveness` và `/actuator/health/readiness`.

### Kiểm chứng: giả lập Ahamove treo

Dùng WireMock trả lời sau 10 giây, đúng kiểu "nhận kết nối mà không trả lời":

```java
@SpringBootTest
@EnableWireMock(@ConfigureWireMock(name = "ahamove", baseUrlProperties = "ahamove.base-url"))
class AhamoveClientResilienceTest {

    @InjectWireMock("ahamove") WireMockServer ahamove;
    @Autowired AhamoveClient client;
    @Autowired CircuitBreakerRegistry circuitBreakers;

    @Test
    void ahamoveTreo_moiLanGoiKhongQua5Giay_vaSau10LanThiNgatMach() {
        ahamove.stubFor(post("/v1/quotes").willReturn(ok().withFixedDelay(10_000)));

        for (int i = 0; i < 10; i++) {
            long start = System.nanoTime();
            Quote quote = client.quote(SAMPLE);
            long ms = (System.nanoTime() - start) / 1_000_000;

            assertThat(quote.isExact()).isFalse();                       // luôn có fallback
            assertThat(ms).isLessThan(5_000);                            // 2 lần × 2s timeout + backoff
        }

        assertThat(circuitBreakers.circuitBreaker("ahamove").getState()).isEqualTo(CircuitBreaker.State.OPEN);

        long start = System.nanoTime();
        client.quote(SAMPLE);
        assertThat((System.nanoTime() - start) / 1_000_000).isLessThan(50);   // ngắt mạch: trả fallback ngay
    }
}
```

`@EnableWireMock` và `@InjectWireMock` đến từ thư viện `wiremock-spring-boot`. Mỗi lần gọi mất khoảng 4,2 giây (2 lần thử, mỗi lần chờ hết 2 giây timeout, cộng 200ms backoff). Sau 5 lần gọi, circuit breaker đã ghi nhận đủ 10 lần thất bại và chuyển sang `OPEN`. Trên staging, có thể giả lập ở tầng mạng bằng Toxiproxy (thêm độ trễ hoặc cắt kết nối giữa app và một phụ thuộc) rồi chạy tải thật. Kết quả mong đợi: `/products` và `/login` giữ nguyên latency, trang thanh toán chậm thêm tối đa khoảng 2 giây trong khoảng 10–20 giây đầu, sau đó trả fallback ngay.

Ở production, theo dõi trạng thái circuit breaker qua `/actuator/circuitbreakers` và metric `resilience4j.circuitbreaker.state` (Micrometer), cảnh báo khi một circuit breaker chuyển sang `OPEN`.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Một service bên ngoài mà bạn phụ thuộc bị chậm. Làm sao để nó không kéo sập cả hệ thống?"*

> "Chậm nguy hiểm hơn chết, vì mỗi lời gọi giữ một thread trong suốt thời gian chờ. Theo định luật Little, số thread bận bằng tốc độ request nhân với thời gian chờ, nên phụ thuộc treo thì hết thread rất nhanh, và mọi endpoint khác chết theo dù không liên quan.
>
> Em bảo vệ theo nhiều lớp. Lớp đầu, bắt buộc, là timeout cho mọi HTTP client, cả connect lẫn read, đặt theo p99 của phụ thuộc và nằm trong ngân sách thời gian của request gốc. Lớp thứ hai là bulkhead, giới hạn số lời gọi đồng thời tới phụ thuộc đó, để dù nó chậm thì cũng chỉ giữ được một phần nhỏ số thread. Lớp thứ ba là circuit breaker: tỉ lệ lỗi hoặc tỉ lệ gọi chậm vượt ngưỡng thì ngắt, từ chối ngay, sau một khoảng thời gian thì cho vài lời gọi thử. Em luôn đặt lại ngưỡng gọi chậm, vì mặc định của Resilience4j là 60 giây. Retry thì chỉ dùng cho lời gọi idempotent, ít lần, không retry khi mạch đang ngắt. Cuối cùng là fallback, do nghiệp vụ quyết định: giá trong cache, giá ước tính, hoặc ẩn tính năng đó đi.
>
> Ở dự án trước, API báo giá của một hãng ship bị treo vào giờ cao điểm, `RestTemplate` không có timeout nên 200 thread của Tomcat kẹt hết, cả website sập khoảng 30 phút. Sau khi thêm timeout 2 giây, bulkhead 20 lời gọi, circuit breaker và fallback từ cache, lần sau hãng đó lỗi thì chỉ trang thanh toán hiện giá ước tính, các phần còn lại không bị ảnh hưởng."

---

## 6. Câu hỏi đào sâu

**"Java 21 có Virtual Threads rồi, bật lên thì không lo hết thread nữa, cần gì bulkhead?"**

> Bật `spring.threads.virtual.enabled=true` (Spring Boot 3.2+) thì Tomcat dùng virtual thread cho mỗi request, nên không còn giới hạn 200 thread. Nhưng tài nguyên bị giữ không biến mất, nó chỉ **chuyển chỗ**. Request chờ Ahamove vẫn chồng chất, mỗi cái giữ một socket, bộ nhớ, và có thể cả một connection DB nếu đang trong transaction (bài 63). Còn Ahamove đang quá tải thì lại nhận được **nhiều** request đồng thời hơn trước, vì không còn giới hạn thread nào kìm lại.
>
> Virtual Threads giải quyết bài toán "thread là tài nguyên đắt", không giải quyết bài toán "chờ vô thời hạn". Timeout, bulkhead (giới hạn bằng semaphore vẫn hoạt động với virtual thread) và circuit breaker vẫn cần y nguyên.

**"Đặt timeout bao nhiêu là hợp lý? Gọi qua nhiều tầng thì sao?"**

> Em đặt read timeout dựa trên p99 hoặc p99.9 latency thực tế của phụ thuộc, cộng một khoảng dư, và kiểm tra xem nó có nằm trong ngân sách của request gốc không. Gọi qua nhiều tầng thì timeout phải **giảm dần** từ ngoài vào trong. Gateway cho 5 giây, service A cho lời gọi sang B 3 giây, B gọi C 2 giây. Nếu tầng trong dài hơn tầng ngoài, tầng ngoài đã bỏ cuộc mà tầng trong vẫn chạy tiếp, làm việc vô ích.
>
> Hệ thống lớn còn truyền **deadline** theo request (gRPC có sẵn cơ chế này), mỗi tầng biết còn bao nhiêu thời gian để quyết định có gọi tiếp hay bỏ luôn.

**"Circuit breaker nên đặt ở đâu: phía gọi hay phía được gọi?"**

> Phía **gọi**. Mục đích của circuit breaker là bảo vệ chính mình khỏi việc chờ một phụ thuộc đang hỏng, và giảm tải cho phụ thuộc đó để nó có thời gian hồi phục. Chỉ phía gọi mới biết lời gọi đang lỗi hay chậm theo góc nhìn của mình, kể cả lỗi mạng giữa đường.
>
> Mỗi phụ thuộc nên có một circuit breaker riêng. Thậm chí mỗi endpoint của cùng một đối tác nên có một cái riêng nếu chúng hỏng độc lập, ví dụ API báo giá chết nhưng API tạo vận đơn vẫn chạy. Dùng chung một circuit breaker cho mọi phụ thuộc thì một bên hỏng sẽ ngắt cả những bên đang khỏe.

---

## 7. Ghi nhớ nhanh

- **Chậm tệ hơn chết**: số thread bận = tốc độ request × thời gian chờ. Phụ thuộc treo + không timeout → hết thread → **cascading failure**.
- **Timeout bắt buộc** cho mọi lời gọi ra ngoài (connect + read). `new RestTemplate()` mặc định **không có timeout**. Timeout giảm dần qua các tầng.
- **Bulkhead** giới hạn số lời gọi đồng thời (bảo vệ ngay từ đầu). **Circuit breaker** ngắt khi tỉ lệ lỗi hoặc chậm vượt ngưỡng (đặt lại `slowCallDurationThreshold`, mặc định là 60 giây).
- **Retry** chỉ cho lời gọi idempotent, 1–2 lần, không retry khi mạch ngắt. Thứ tự Resilience4j: `Retry(CircuitBreaker(RateLimiter(TimeLimiter(Bulkhead(method)))))`. **Fallback chỉ ở lớp ngoài cùng.**
- **Fallback** là quyết định nghiệp vụ: cache, giá ước tính, ẩn tính năng. Liveness không kiểm tra phụ thuộc ngoài, actuator chạy port riêng.
- Virtual Threads **không thay** được timeout, bulkhead, circuit breaker: tài nguyên bị giữ chỉ chuyển sang chỗ khác.
