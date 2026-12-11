---
title: "Một đối tác gọi API 3.000 lần mỗi giây, cả hệ thống chậm theo"
number: 24
read_time: 12
frequency: 4
level: Mid
description: "Rate limit theo từng client: fixed window, sliding window, token bucket khác nhau thế nào. Giới hạn ở nginx, Bucket4j hay Redis khi chạy nhiều instance, trả 429 + Retry-After, và Redis chết thì làm gì."
tags:
  - api
  - rate-limit
  - redis
  - spring
---

# Bài 24: Một đối tác gọi API 3.000 lần mỗi giây, cả hệ thống chậm theo

> **Phần 4: Thiết kế API** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Spring Security, Spring Data Redis (Redis 7), Bucket4j
>
> **Sau bài này bạn trả lời được:** Rate limiting là gì, đặt ở đâu? Token bucket, fixed window, sliding window khác nhau thế nào? Chạy nhiều instance thì đếm thế nào?

---

## 1. Bối cảnh

Hệ thống mở API cho khoảng 40 đối tác bán hàng để tra tồn kho và đặt hàng. Bình thường mỗi đối tác gọi khoảng 10–30 request mỗi giây.

14h chiều thứ Tư, dashboard đổi màu:

```
p99 latency  GET /api/v1/products/{id}/stock     120ms → 9.800ms
p99 latency  POST /api/v1/orders                 250ms → timeout
HikariPool-1 - Connection is not available, request timed out after 30000ms.   (bài 63)
DB CPU       35% → 100%
```

Mọi API đều chậm, kể cả web và app của chính mình. Lọc log theo API key thì thấy một đối tác chiếm **khoảng 92%** lượng request:

```
api_key=pk_live_...a91f   GET /api/v1/products/*/stock   ~3.000 req/s
```

Đối tác vừa deploy bản mới, trong đó job đồng bộ tồn kho bị lỗi: thay vì gọi từng sản phẩm một lần mỗi 5 phút, nó gọi liên tục không nghỉ, với 20 thread song song. Team phải gọi điện cho đối tác và chờ họ tắt job, mất khoảng 40 phút.

---

## 2. Vì sao xảy ra: tài nguyên dùng chung, không có ai giới hạn từng client

Mọi client cùng dùng chung một nhóm tài nguyên: thread của Tomcat, connection của HikariCP, CPU của database. Không có giới hạn theo từng client thì client nào gọi nhiều nhất sẽ chiếm hết, và mọi client khác cùng chịu (hiện tượng "noisy neighbor"):

```
Đối tác lỗi  ██████████████████████████████████████████  3.000 req/s ┐
39 đối tác   ███                                            300 req/s ├─► 30 connection DB → hết sạch
Web, app     ██                                             200 req/s ┘    → mọi request chờ 30 giây
```

**Rate limiting** là giới hạn số request mà một client được gửi trong một khoảng thời gian. Có 3 thuật toán hay gặp:

**Fixed window**: đếm số request trong từng khung cố định, ví dụ mỗi phút. Đơn giản, nhưng ở ranh giới giữa 2 khung, client có thể gửi gấp đôi giới hạn:

```
Giới hạn 100 req/phút
        10:00:00                   10:01:00                   10:02:00
           │       khung 1           │        khung 2           │
           │                   100 ▲ │ ▲ 100                    │
                                   └─┴─┘ 200 request trong 2 giây, vẫn "hợp lệ"
```

**Sliding window**: tính theo 60 giây gần nhất tính từ hiện tại, thay vì theo khung cố định. Không có vấn đề ở ranh giới, nhưng tốn bộ nhớ hơn (bản "log" lưu thời điểm của từng request) hoặc chỉ gần đúng (bản "counter" nội suy từ 2 khung).

**Token bucket**: mỗi client có một cái xô chứa tối đa `capacity` token. Token được thêm vào đều đặn với tốc độ `refill` mỗi giây. Mỗi request lấy một token, xô hết token thì từ chối:

```
capacity = 100, refill = 50 token/giây

  Client im lặng một lúc   → xô đầy 100 token → được gửi dồn 100 request một lúc (burst)
  Sau đó gửi liên tục      → chỉ được khoảng 50 req/s (bằng tốc độ thêm token)
```

Token bucket cho phép **dồn ngắn** (client vừa mở app, tải nhiều thứ cùng lúc) nhưng vẫn giữ **tốc độ trung bình**. Đây là thuật toán được dùng nhiều nhất cho API: Bucket4j, Spring Cloud Gateway, AWS API Gateway đều dùng nó hoặc biến thể của nó.

Quy tắc rút ra: **API cho bên ngoài gọi phải có giới hạn theo từng client, kiểm tra trước khi request chạm vào database, và khi từ chối thì trả `429` kèm thông tin để client biết phải chậm lại bao lâu.**

---

## 3. Các cách làm

### Đếm theo cái gì?

- **Theo API key hoặc client id** với API cho đối tác. Đừng đếm theo IP: đối tác chạy sau NAT, nhiều server chung một IP, hoặc một server đổi IP liên tục.
- **Theo user id** với API của app, sau khi đã đăng nhập.
- **Theo IP** chỉ cho các endpoint chưa đăng nhập như login, đăng ký, quên mật khẩu, để chống dò mật khẩu.
- **Theo gói dịch vụ**: gói cơ bản 20 req/s, gói doanh nghiệp 200 req/s. Giới hạn là một phần của hợp đồng với đối tác, không chỉ là một biện pháp kỹ thuật.
- **Theo độ "nặng" của endpoint**: tra tồn kho 1 token, xuất báo cáo 50 token. Hoặc tách thành các xô riêng.

### Cách 1: Ở nginx hoặc API gateway

```nginx
limit_req_zone $http_x_api_key zone=partners:20m rate=50r/s;

server {
    location /api/v1/ {
        limit_req zone=partners burst=100 nodelay;
        limit_req_status 429;
        proxy_pass http://app;
    }
}
```

Chặn rất sớm, request bị từ chối không đi tới ứng dụng, và rất nhẹ. Nhưng mỗi node nginx đếm riêng (3 node thì giới hạn thực tế gấp 3), giới hạn nằm cứng trong file cấu hình, không biết đối tác nào thuộc gói nào, và API key chưa được kiểm tra là thật hay giả. Dùng làm **lớp ngoài** để chặn lưu lượng bất thường, không nên là lớp duy nhất.

### Cách 2: Trong ứng dụng, bộ nhớ của từng instance (Bucket4j)

```java
Bucket bucket = Bucket.builder()
        .addLimit(limit -> limit.capacity(100).refillGreedy(50, Duration.ofSeconds(1)))
        .build();

ConsumptionProbe probe = bucket.tryConsumeAndReturnRemaining(1);
if (!probe.isConsumed()) {
    long waitSeconds = TimeUnit.NANOSECONDS.toSeconds(probe.getNanosToWaitForRefill()) + 1;
    // trả 429, Retry-After: waitSeconds
}
```

Mỗi client một `Bucket`, lưu trong một `Map` (hoặc cache có giới hạn kích thước như Caffeine để không phình bộ nhớ). Rất nhanh, không phụ thuộc gì bên ngoài. Nhược điểm là mỗi instance đếm riêng: 3 instance thì đối tác được gấp 3 giới hạn, và số instance đổi theo autoscale. Có thể chia giới hạn cho số instance, nhưng load balancer không chia đều tuyệt đối, nên con số chỉ đúng gần đúng.

### Cách 3: Đếm chung bằng Redis (nên dùng khi chạy nhiều instance)

Mọi instance cùng đọc và ghi một xô duy nhất trong Redis. Đọc rồi ghi xô phải là **một thao tác nguyên tử**, nếu không 2 instance cùng đọc "còn 1 token" thì cả hai đều cho qua. Cách làm chuẩn là một Lua script, vì Redis chạy cả script như một lệnh duy nhất:

```lua
-- KEYS[1] = khóa xô của client; ARGV = capacity, refill mỗi giây, số token cần lấy
local capacity = tonumber(ARGV[1])
local rate     = tonumber(ARGV[2])
local cost     = tonumber(ARGV[3])

local t   = redis.call('TIME')                       -- giờ của Redis, không dùng giờ của từng instance
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)

local b      = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(b[1]) or capacity
local ts     = tonumber(b[2]) or now

tokens = math.min(capacity, tokens + (now - ts) / 1000 * rate)   -- thêm token theo thời gian đã trôi qua

local allowed = 0
if tokens >= cost then
    tokens = tokens - cost
    allowed = 1
end

redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
redis.call('PEXPIRE', KEYS[1], math.ceil(capacity / rate * 1000) + 1000)   -- xô đầy lại thì tự xóa key
return { allowed, math.floor(tokens) }
```

Script không lưu từng request, chỉ lưu 2 số cho mỗi client, nên rất nhẹ: mỗi request thêm một lần gọi Redis, khoảng dưới 1ms trong cùng mạng nội bộ.

Bucket4j cũng có sẵn bản chạy trên Redis (module `bucket4j-redis`), và Spring Cloud Gateway có filter `RequestRateLimiter` dùng Redis. Nếu dự án đã có gateway thì dùng sẵn của gateway là hợp lý nhất. Script trên dùng khi bạn cần tự kiểm soát trong ứng dụng.

### Từ chối thế nào cho đúng

```http
HTTP/1.1 429 Too Many Requests
Retry-After: 2
X-RateLimit-Limit: 50
X-RateLimit-Remaining: 0
Content-Type: application/problem+json

{ "type": "https://api.shop.vn/problems/rate-limited", "status": 429,
  "title": "Too many requests", "detail": "Limit is 50 requests/second for your plan.",
  "code": "RATE_LIMITED" }
```

- `Retry-After` cho client biết chờ bao lâu, để client retry đúng lúc thay vì retry dồn dập (bài 39).
- Các header `X-RateLimit-*` không phải chuẩn chính thức, nhưng được dùng rộng rãi. IETF đang có bản draft chuẩn hóa thành `RateLimit` và `RateLimit-Policy`.
- Ghi rõ giới hạn của từng gói trong tài liệu API, để đối tác thiết kế job của họ cho phù hợp.

### Redis chết thì sao?

Phải quyết từ trước: **fail-open** (cho qua hết) hay **fail-closed** (chặn hết). Với rate limit chống quá tải, đa số chọn fail-open: Redis chết mà chặn hết request thì chính rate limiter làm sập hệ thống. Kèm theo đó là cảnh báo, và có thể chuyển tạm sang đếm trong bộ nhớ (Bucket4j) để vẫn còn một lớp bảo vệ thô. Riêng các endpoint nhạy cảm như login thì có thể chọn fail-closed.

### So sánh các cách làm

| Cách làm | Ưu điểm | Nhược điểm | Khi nào chọn |
|---|---|---|---|
| nginx `limit_req` | Rất nhẹ, chặn trước khi tới ứng dụng | Mỗi node đếm riêng, cấu hình cứng, không biết gói dịch vụ | Lớp ngoài, chặn lưu lượng bất thường |
| API gateway (Spring Cloud Gateway, Kong, AWS) | Tập trung một chỗ cho mọi service, có sẵn Redis | Phải có và vận hành gateway | Đã có gateway, nhiều service |
| Bucket4j trong bộ nhớ | Nhanh nhất, không phụ thuộc gì | Mỗi instance đếm riêng, giới hạn thực tế đổi theo số instance | Một instance, hoặc làm dự phòng khi Redis chết |
| **Redis + Lua (hoặc bucket4j-redis)** | Đếm chính xác trên mọi instance, theo gói dịch vụ | Thêm một lần gọi Redis mỗi request, phụ thuộc Redis | Nhiều instance, giới hạn theo hợp đồng với đối tác |
| Giới hạn số request đồng thời (bulkhead) | Bảo vệ endpoint nặng mà rate không bắt được | Không giới hạn tổng lượng request | Endpoint chạy lâu: báo cáo, xuất file (bài 25) |

---

## 4. Code sau khi sửa

Dự án chọn **Redis + Lua** cho giới hạn theo gói của từng đối tác, cộng `limit_req` ở nginx với ngưỡng cao (500 req/s mỗi key) làm lớp ngoài.

```java
public record RateLimitPlan(int capacity, int refillPerSecond) {}

public record RateLimitResult(boolean allowed, long remaining) {}

@Component
@RequiredArgsConstructor
@Slf4j
public class RedisRateLimiter {

    private final StringRedisTemplate redis;
    private final MeterRegistry meters;
    private final RedisScript<List> tokenBucket =
            RedisScript.of(new ClassPathResource("redis/token-bucket.lua"), List.class);

    @SuppressWarnings("unchecked")
    public RateLimitResult tryConsume(String clientId, RateLimitPlan plan, int cost) {
        try {
            List<Long> r = redis.execute(tokenBucket, List.of("rl:" + clientId),
                    String.valueOf(plan.capacity()), String.valueOf(plan.refillPerSecond()), String.valueOf(cost));
            return new RateLimitResult(r.get(0) == 1L, r.get(1));
        } catch (DataAccessException e) {                                     // Redis chết hoặc timeout
            meters.counter("ratelimit.redis.errors").increment();
            log.warn("Rate limiter fail-open cho client {}: {}", clientId, e.getMessage());
            return new RateLimitResult(true, -1);                             // fail-open
        }
    }
}
```

Filter đặt **sau** bước xác thực API key trong Spring Security filter chain (bài 13), để biết request thuộc đối tác nào và gói nào:

```java
@RequiredArgsConstructor
public class PartnerRateLimitFilter extends OncePerRequestFilter {

    private final RedisRateLimiter limiter;
    private final PartnerPlanCache plans;                    // gói của từng đối tác, cache vài phút
    private final ObjectMapper json;

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        var auth = SecurityContextHolder.getContext().getAuthentication();
        if (!(auth != null && auth.getPrincipal() instanceof PartnerPrincipal partner)) {
            chain.doFilter(req, res);                       // không phải request của đối tác
            return;
        }

        RateLimitPlan plan = plans.planOf(partner.partnerId());
        RateLimitResult result = limiter.tryConsume(partner.partnerId(), plan, costOf(req));

        res.setHeader("X-RateLimit-Limit", String.valueOf(plan.refillPerSecond()));
        if (result.remaining() >= 0) {
            res.setHeader("X-RateLimit-Remaining", String.valueOf(result.remaining()));
        }
        if (!result.allowed()) {
            res.setStatus(HttpStatus.TOO_MANY_REQUESTS.value());
            res.setHeader(HttpHeaders.RETRY_AFTER, "1");
            res.setContentType(MediaType.APPLICATION_PROBLEM_JSON_VALUE);
            var pd = ProblemDetail.forStatusAndDetail(HttpStatus.TOO_MANY_REQUESTS,
                    "Limit is %d requests/second for your plan.".formatted(plan.refillPerSecond()));
            pd.setProperty("code", "RATE_LIMITED");
            json.writeValue(res.getOutputStream(), pd);
            return;                                         // ✓ dừng ở đây, không chạm DB
        }
        chain.doFilter(req, res);
    }

    private int costOf(HttpServletRequest req) {
        return req.getRequestURI().startsWith("/api/v1/reports") ? 20 : 1;
    }
}

@Configuration
class SecurityConfig {

    @Bean
    SecurityFilterChain partnerApi(HttpSecurity http, ApiKeyService apiKeys,
                                   RedisRateLimiter limiter, PartnerPlanCache plans, ObjectMapper json) throws Exception {
        return http
                .securityMatcher("/api/v1/**")
                .addFilterBefore(new ApiKeyAuthenticationFilter(apiKeys), AuthorizationFilter.class)
                .addFilterAfter(new PartnerRateLimitFilter(limiter, plans, json), ApiKeyAuthenticationFilter.class)
                // ... authorizeHttpRequests, stateless session: bài 13
                .build();
    }
}
```

Cả 2 filter đều được tạo bằng `new`, không đánh dấu `@Component`. Nếu là bean, Spring Boot sẽ tự đăng ký thêm nó làm servlet filter, và mỗi request bị trừ token 2 lần.

### Kiểm chứng: test giới hạn, rồi bắn tải thật

Test tích hợp với Redis thật:

```java
@SpringBootTest
@Testcontainers
class RedisRateLimiterIT {

    @Container @ServiceConnection(name = "redis")
    static GenericContainer<?> redis = new GenericContainer<>("redis:7-alpine").withExposedPorts(6379);

    @Autowired RedisRateLimiter limiter;

    @Test
    void capacity10_refill1_gui15LanLienTiep_chiQuaKhoang10() {
        var plan = new RateLimitPlan(10, 1);
        long allowed = IntStream.range(0, 15)
                .filter(i -> limiter.tryConsume("test-client", plan, 1).allowed())
                .count();
        assertThat(allowed).isBetween(10L, 11L);            // 10 từ xô đầy, có thể thêm 1 do refill
    }
}
```

Trên staging, dùng k6 giả lập đúng sự cố: một API key bắn 500 req/s, trong khi một kịch bản khác gọi API bình thường như người dùng thật.

```javascript
import http from 'k6/http';

export const options = {
  scenarios: {
    noisy:  { executor: 'constant-arrival-rate', rate: 500, timeUnit: '1s', duration: '2m',
              preAllocatedVUs: 200, exec: 'noisy' },
    normal: { executor: 'constant-arrival-rate', rate: 20,  timeUnit: '1s', duration: '2m',
              preAllocatedVUs: 20,  exec: 'normal' },
  },
};

export function noisy()  { http.get(`${__ENV.BASE}/api/v1/products/1/stock`, { headers: { 'X-Api-Key': __ENV.NOISY_KEY } }); }
export function normal() { http.get(`${__ENV.BASE}/api/v1/products/2/stock`, { headers: { 'X-Api-Key': __ENV.NORMAL_KEY } }); }
```

Kết quả mong đợi: key gây ồn nhận khoảng 50 response `200` mỗi giây, phần còn lại là `429`, còn p99 latency của key bình thường gần như không đổi so với lúc không có tải. Ở production, thêm dashboard số response `429` theo từng đối tác. Một đối tác bị `429` liên tục thì nên chủ động liên hệ họ, vì nhiều khả năng job của họ đang lỗi giống hệt hôm thứ Tư.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Bạn thiết kế rate limiting cho API thế nào?"*

> "Đầu tiên là chọn đếm theo cái gì. API cho đối tác thì đếm theo API key và theo gói dịch vụ, API của app thì theo user id, endpoint chưa đăng nhập như login thì theo IP. Đếm theo IP với đối tác là sai, vì họ thường chạy sau NAT.
>
> Thuật toán em hay dùng là token bucket. Mỗi client có một xô với dung lượng tối đa và tốc độ thêm token cố định, mỗi request lấy một token. Nó cho phép dồn ngắn nhưng vẫn giữ tốc độ trung bình, và không bị lỗi gửi gấp đôi ở ranh giới như fixed window.
>
> Chạy nhiều instance thì em đếm chung bằng Redis, với Lua script để đọc và ghi xô trong một thao tác nguyên tử, lấy giờ của Redis để không lệch giữa các instance. Filter đặt sau bước xác thực và trước mọi truy cập DB. Từ chối thì trả `429` kèm `Retry-After`. Redis chết thì em fail-open kèm cảnh báo, vì để rate limiter chặn hết thì chính nó làm sập hệ thống. Ngoài cùng vẫn có `limit_req` của nginx với ngưỡng cao để chặn lưu lượng bất thường.
>
> Ở dự án trước, một đối tác deploy job lỗi gọi 3.000 request mỗi giây, làm cạn connection pool và chậm cả web lẫn app của mình trong khoảng 40 phút. Sau khi có giới hạn theo gói, lần sau một đối tác khác bị lỗi tương tự, họ chỉ nhận `429`, còn các client khác không bị ảnh hưởng."

---

## 6. Câu hỏi đào sâu

**"Token bucket khác leaky bucket thế nào?"**

> Token bucket giới hạn **đầu vào**: có token thì cho qua ngay, nên cho phép dồn ngắn đến bằng dung lượng của xô. Leaky bucket thì giống một cái phễu: request vào hàng đợi, và được xử lý ra với tốc độ **cố định**, đầy hàng đợi thì từ chối. Nó làm **đầu ra** đều đặn, không có lúc dồn.
>
> Với API công khai, token bucket hợp hơn vì client thật thường gửi theo đợt, như app mở ra tải nhiều thứ cùng lúc. Leaky bucket hợp khi chính mình là bên gửi và phía nhận yêu cầu tốc độ đều, ví dụ gửi SMS qua nhà mạng giới hạn 100 tin mỗi giây. `limit_req` của nginx thật ra chạy theo kiểu leaky bucket, và tham số `burst` là kích thước hàng đợi.

**"Rate limit ở gateway hay trong ứng dụng?"**

> Cả hai, mỗi tầng một mục đích. Gateway hoặc nginx chặn sớm và rẻ, dùng để chặn lưu lượng bất thường với ngưỡng cao, kể cả request chưa xác thực. Trong ứng dụng thì biết được nhiều hơn: đối tác nào, gói gì, endpoint nặng hay nhẹ. Nên giới hạn theo hợp đồng em đặt ở đó, hoặc ở gateway nếu gateway đã xác thực và biết gói của client.
>
> Cũng cần nhớ rate limit không thay được việc chống DDoS. Tấn công từ hàng nghìn IP thì vẫn làm nghẽn băng thông và tầng mạng trước khi tới ứng dụng. Việc đó phải xử lý ở CDN hoặc WAF.

**"Bị `429` thì phía client nên làm gì? Nếu mình là bên gọi API của người khác?"**

> Đọc `Retry-After` và chờ đúng khoảng đó. Không có header thì dùng exponential backoff có jitter (bài 39). Không được retry ngay lập tức, vì như vậy chỉ làm xô của mình không bao giờ đầy lại được. Tốt hơn nữa là chủ động giới hạn phía mình thấp hơn giới hạn của đối tác, ví dụ dùng `RateLimiter` của Resilience4j hoặc một Bucket4j `Bucket` ở phía gọi, để không bao giờ chạm `429`. Job đồng bộ của đối tác trong bài nếu có giới hạn như vậy ở phía họ thì đã không gây ra sự cố.

---

## 7. Ghi nhớ nhanh

- Không có giới hạn theo client thì **một client lỗi làm chậm mọi client** (noisy neighbor): hết connection pool, hết thread.
- Đếm theo **API key hoặc gói** (đối tác), **user id** (app), **IP** (chỉ cho login, đăng ký). Endpoint nặng tốn nhiều token hơn.
- **Token bucket** (`capacity` + `refill`): cho dồn ngắn, giữ tốc độ trung bình. Fixed window bị gấp đôi ở ranh giới.
- Nhiều instance thì đếm chung bằng **Redis + Lua** (nguyên tử, dùng `TIME` của Redis). Redis chết thì **fail-open** + cảnh báo.
- Từ chối bằng **`429` + `Retry-After`** + header `X-RateLimit-*`. Filter đặt **sau xác thực, trước DB**. nginx `limit_req` làm lớp ngoài.
