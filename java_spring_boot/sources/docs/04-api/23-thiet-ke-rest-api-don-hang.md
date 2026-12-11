---
title: "API đơn hàng trả 200 cho mọi lỗi, đổi một field là app cũ crash"
number: 23
read_time: 12
frequency: 5
level: Mid
description: "Thiết kế lại REST API cho module đơn hàng: đặt tên resource, hành động không phải CRUD, status code, format lỗi theo RFC 9457 (`ProblemDetail`), phân trang, `ETag`/`If-Match` chống ghi đè, và đổi API mà không làm vỡ client cũ."
tags:
  - api
  - rest
  - spring
---

# Bài 23: API đơn hàng trả 200 cho mọi lỗi, đổi một field là app cũ crash

> **Phần 4: Thiết kế API** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Spring Web MVC, Spring Data JPA
>
> **Sau bài này bạn trả lời được:** Thiết kế REST API cho một module thế nào? Dùng status code nào cho trường hợp nào? Versioning API ra sao để không làm vỡ client cũ?

---

## 1. Bối cảnh

API đơn hàng được viết dần qua 3 năm, mỗi người thêm một ít:

```
POST /api/getOrderList              body: {"page": 3, "status": "PAID"}
POST /api/createOrder
POST /api/updateOrderStatus         body: {"id": 981, "status": "CANCELLED"}
GET  /api/cancelOrder?id=981        ← GET mà lại hủy đơn
POST /api/order/detail/981
```

Response thì endpoint nào cũng trả `200`:

```json
{ "success": false, "code": "E1023", "message": "Order not found", "data": null }
```

Trong một tháng có 3 sự cố:

1. Team backend đổi field `total` thành `totalAmount` cho rõ nghĩa. App mobile bản cũ (khoảng 30% người dùng chưa cập nhật) đọc `total` ra `null` và **crash** ở màn hình chi tiết đơn.
2. Dashboard giám sát báo tỉ lệ lỗi 0% suốt một buổi sáng, trong khi thật ra có khoảng 8% request đặt hàng thất bại. Mọi response đều là `200` nên giám sát không thấy gì.
3. Một công cụ quét link trong ứng dụng chat nội bộ của CSKH tự mở các URL được dán vào để tạo preview. Một URL `GET /api/cancelOrder?id=...` bị dán vào, và đơn bị hủy.

Nhóm mobile và đối tác đề nghị *"làm lại API cho chuẩn"*. Bài này là bản thiết kế lại đó.

---

## 2. Vì sao xảy ra: API là hợp đồng, và HTTP đã có sẵn ngôn ngữ chung

Backend deploy lúc nào cũng được, nhưng **client thì không**. App mobile bản cũ sống trên máy người dùng hàng tháng trời. Hệ thống của đối tác chỉ cập nhật khi họ có thời gian. Vì vậy API là một **hợp đồng**: đổi một bên mà bên kia không biết thì vỡ.

Còn lý do HTTP quan trọng: không chỉ client đọc response. Rất nhiều thứ nằm giữa cũng hiểu ngữ nghĩa HTTP và hành động theo nó:

| Thành phần | Dựa vào | Khi API dùng sai |
|---|---|---|
| Monitoring, APM, load balancer | Status code `5xx` để tính tỉ lệ lỗi, cảnh báo | Mọi lỗi đều `200`, nên không ai biết hệ thống đang lỗi |
| Client, thư viện HTTP | `GET` là an toàn, `5xx` và `429` thì có thể retry | Retry nhầm `POST`, hoặc không retry khi đáng lẽ nên retry |
| Cache, CDN, trình duyệt | `GET` có thể cache, có thể gọi trước | Link `GET` để hủy đơn bị bot mở ra là hủy thật |
| API gateway, WAF | Method, path, status để định tuyến, giới hạn, chặn | Mọi thứ là `POST /api/xxx`, không phân biệt được gì |

Quy tắc rút ra: **dùng đúng ngữ nghĩa của HTTP (method, status code, header) để mọi thứ nằm giữa đều hiểu API của bạn, và chỉ thay đổi API theo cách tương thích ngược, vì bạn không kiểm soát được lúc nào client cập nhật.**

---

## 3. Thiết kế lại từng phần

### Resource và URL

URL là **danh từ** (tài nguyên), method là **động từ**:

| Trước | Sau | Ghi chú |
|---|---|---|
| `POST /api/getOrderList` | `GET /api/v1/orders?status=PAID&limit=20` | Đọc dữ liệu thì dùng `GET`, filter đặt trong query string |
| `POST /api/createOrder` | `POST /api/v1/orders` | Trả `201 Created` + header `Location` |
| `POST /api/order/detail/981` | `GET /api/v1/orders/981` | |
| `POST /api/updateOrderStatus` | Không có endpoint chung để đổi trạng thái | Mỗi chuyển trạng thái có ý nghĩa nghiệp vụ là một hành động riêng (bên dưới) |
| `GET /api/cancelOrder?id=981` | `POST /api/v1/orders/981/cancellation` | **Không bao giờ** dùng `GET` để thay đổi dữ liệu |
| | `GET /api/v1/orders/981/items` | Tài nguyên con thuộc về đơn |

Danh từ số nhiều, chữ thường, gạch nối giữa các từ (`/shipping-addresses`). Không lồng sâu quá 2 tầng: `/orders/981/items` thì được, `/users/5/orders/981/items/3/reviews` thì nên tách.

**Hành động không phải CRUD** như hủy đơn, hoàn tiền, xác nhận giao hàng thì sao? Có 2 cách phổ biến:

- Coi hành động là một tài nguyên con: `POST /orders/981/cancellation`, `POST /orders/981/refunds`. Hoàn tiền có thể có nhiều lần, có id riêng, xem lại được, nên cách này rất tự nhiên.
- Dùng "custom method" theo kiểu Google API: `POST /orders/981:cancel`.

Chọn một kiểu và dùng nhất quán. Đừng tạo `PATCH /orders/981 {"status": "CANCELLED"}`: hủy đơn không chỉ là đổi một field. Nó còn phải kiểm tra trạng thái hiện tại, hoàn tiền, trả kho, gửi email, và mỗi chuyển trạng thái có quy tắc riêng.

### Status code: dùng đúng nhóm, đủ cho client quyết định

| Code | Khi nào | Ví dụ trong module đơn hàng |
|---|---|---|
| `200 OK` | Thành công, có body | `GET /orders/981` |
| `201 Created` | Tạo mới, kèm header `Location` | `POST /orders` |
| `202 Accepted` | Đã nhận, xử lý sau | Xuất báo cáo (bài 35) |
| `204 No Content` | Thành công, không có body | `DELETE /carts/me/items/3` |
| `400 Bad Request` | Request sai định dạng, sai kiểu, thiếu field | `quantity: "abc"` |
| `401 Unauthorized` | Chưa đăng nhập, token hết hạn | |
| `403 Forbidden` | Đã đăng nhập nhưng không có quyền | Nhân viên kho gọi API hoàn tiền |
| `404 Not Found` | Không tồn tại, **hoặc tồn tại nhưng user không được thấy** | User A xem đơn của user B (bài 57) |
| `409 Conflict` | Xung đột với trạng thái hiện tại | Hủy đơn đã giao |
| `412 Precondition Failed` | `If-Match` không khớp, dữ liệu đã bị người khác sửa | Hai nhân viên cùng sửa địa chỉ đơn |
| `422 Unprocessable Content` | Request đúng định dạng nhưng vi phạm quy tắc nghiệp vụ | Mã giảm giá đã hết hạn |
| `429 Too Many Requests` | Vượt giới hạn tần suất | Bài 24 |
| `500` / `502` / `503` / `504` | Lỗi phía server / service phía sau lỗi / tạm quá tải / service phía sau timeout | |

Ranh giới giữa `400` và `422` thì các team chọn khác nhau. Có team dùng `400` cho mọi lỗi phía client và phân biệt bằng mã lỗi trong body. Điều quan trọng là **nhất quán** và **đúng nhóm**: lỗi do client là `4xx`, client sửa request rồi mới gửi lại. Lỗi do server là `5xx`, client có thể thử lại sau.

### Format lỗi: Problem Details (RFC 9457)

Thay vì tự nghĩ ra `{"success": false, "code": ...}`, dùng chuẩn **Problem Details** (RFC 9457, thay thế RFC 7807). Spring 6 có sẵn class `ProblemDetail`:

```http
HTTP/1.1 409 Conflict
Content-Type: application/problem+json

{
  "type": "https://api.shop.vn/problems/order-not-cancellable",
  "title": "Order cannot be cancelled",
  "status": 409,
  "detail": "Order 981 is already SHIPPED",
  "instance": "/api/v1/orders/981/cancellation",
  "code": "ORDER_NOT_CANCELLABLE",
  "currentStatus": "SHIPPED"
}
```

`type`, `title`, `status`, `detail`, `instance` là các field chuẩn. Field riêng như `code` hay `currentStatus` thì thêm vào được. Client xử lý theo `code` (ổn định, máy đọc được), còn hiển thị theo `detail` hoặc tự dịch. Cách gom mọi exception về format này ở một chỗ (`@RestControllerAdvice`) nằm ở bài 15.

### Phân trang, filter, sort

```
GET /api/v1/orders?status=PAID&createdFrom=2026-12-01&sort=-createdAt&limit=20&cursor=eyJpZCI6OTgxfQ
```

```json
{
  "items": [ ... ],
  "nextCursor": "eyJpZCI6OTYwfQ",
  "hasMore": true
}
```

- Dùng **cursor** (keyset) cho danh sách lớn hoặc cuộn vô hạn. Dùng offset/page chỉ khi thật sự cần nhảy tới trang N (bài 20).
- **Luôn có `limit` tối đa** ở server (ví dụ 100), kể cả khi client không gửi. Thiếu giới hạn thì `GET /orders` trả về 2 triệu dòng.
- Bọc danh sách trong object (`{"items": [...]}`) thay vì trả thẳng mảng, để sau này thêm `nextCursor`, `total` mà không làm vỡ client.

### Chống ghi đè: `ETag` và `If-Match`

Hai nhân viên CSKH cùng mở đơn 981, cùng sửa địa chỉ giao hàng. Người lưu sau ghi đè mất thay đổi của người lưu trước. Dùng `@Version` của entity (bài 18) làm `ETag`:

```
GET /api/v1/orders/981           → 200, ETag: "7"
PATCH /api/v1/orders/981          If-Match: "7"   → 200, ETag: "8"
PATCH /api/v1/orders/981          If-Match: "7"   → 412 Precondition Failed (đã là version 8)
```

### Đổi API mà không làm vỡ client

Phần lớn thay đổi **không cần** version mới nếu chỉ thay đổi theo kiểu tương thích ngược:

| Thay đổi | Tương thích ngược? |
|---|---|
| Thêm field mới vào response | ✓ Có (với điều kiện client bỏ qua field lạ, xem bên dưới) |
| Thêm query param hoặc field **tùy chọn** vào request | ✓ Có |
| Thêm endpoint mới | ✓ Có |
| Đổi tên, xóa field trong response | ✗ Không |
| Đổi kiểu dữ liệu (`"total": 500000` → `"total": "500000"`) | ✗ Không |
| Thêm field **bắt buộc** vào request | ✗ Không |
| Thêm giá trị mới vào enum trong response | ⚠ Tùy client: client dùng `switch` không có `default` có thể vỡ |

Vụ `total` → `totalAmount` lẽ ra làm thế này: **thêm** `totalAmount`, giữ `total` song song, đánh dấu `total` là deprecated trong tài liệu, theo dõi xem còn client nào đọc nó không, rồi mới xóa ở version sau.

Hai việc nên ghi rõ trong tài liệu API ngay từ đầu: **client phải bỏ qua field không biết**, và **phải chịu được giá trị enum lạ**. Với Jackson, phía client Java đặt `FAIL_ON_UNKNOWN_PROPERTIES = false`. Spring Boot đã tắt sẵn tùy chọn này cho `ObjectMapper` mà nó tự cấu hình.

Khi thật sự phải đổi không tương thích, mới cần version mới:

| Cách versioning | Ví dụ | Ưu điểm | Nhược điểm |
|---|---|---|---|
| **Trong URL** | `/api/v1/orders`, `/api/v2/orders` | Dễ thấy, dễ định tuyến ở gateway, dễ test bằng trình duyệt | URL của cùng một tài nguyên đổi theo version |
| Header riêng | `API-Version: 2` | URL giữ nguyên | Khó thấy, dễ quên gửi, cache phải để ý `Vary` |
| Media type | `Accept: application/vnd.shop.v2+json` | Đúng tinh thần HTTP nhất | Phức tạp nhất cho client và tài liệu |

Version trong URL là lựa chọn phổ biến và dễ vận hành nhất. Khi bỏ một version cũ, báo trước cho client bằng header: `Deprecation` (RFC 9745) cho biết endpoint đã bị deprecated, `Sunset` (RFC 8594) cho biết thời điểm nó ngừng hoạt động.

---

## 4. Code sau khi sửa

```java
@RestController
@RequestMapping("/api/v1/orders")
@RequiredArgsConstructor
public class OrderController {

    private final OrderService orderService;
    private final OrderQueryService orderQuery;

    @GetMapping
    public OrderPage list(@RequestParam(required = false) OrderStatus status,
                          @RequestParam(required = false) String cursor,
                          @RequestParam(defaultValue = "20") @Max(100) int limit,
                          @AuthenticationPrincipal AppUser user) {
        return orderQuery.list(user.id(), status, cursor, limit);
    }

    @GetMapping("/{id}")
    public ResponseEntity<OrderResponse> get(@PathVariable long id, @AuthenticationPrincipal AppUser user) {
        OrderResponse order = orderQuery.getForUser(id, user.id());          // không phải của user → 404
        return ResponseEntity.ok().eTag(String.valueOf(order.version())).body(order);
    }

    @PostMapping
    public ResponseEntity<OrderResponse> create(@RequestHeader("Idempotency-Key") UUID idempotencyKey,
                                                @RequestBody @Valid CreateOrderRequest req,
                                                @AuthenticationPrincipal AppUser user) {
        OrderResponse created = orderService.create(user.id(), idempotencyKey, req);   // idempotent: bài 22
        URI location = URI.create("/api/v1/orders/" + created.id());
        return ResponseEntity.created(location).eTag(String.valueOf(created.version())).body(created);
    }

    @PatchMapping("/{id}/shipping-address")
    public ResponseEntity<OrderResponse> changeAddress(@PathVariable long id,
                                                       @RequestHeader(HttpHeaders.IF_MATCH) String ifMatch,
                                                       @RequestBody @Valid AddressRequest req,
                                                       @AuthenticationPrincipal AppUser user) {
        long expectedVersion = Long.parseLong(ifMatch.replace("\"", ""));
        OrderResponse updated = orderService.changeAddress(id, user.id(), expectedVersion, req);   // lệch → 412
        return ResponseEntity.ok().eTag(String.valueOf(updated.version())).body(updated);
    }

    @PostMapping("/{id}/cancellation")
    public OrderResponse cancel(@PathVariable long id, @RequestBody @Valid CancelRequest req,
                                @AuthenticationPrincipal AppUser user) {
        return orderService.cancel(id, user.id(), req.reason());              // đã giao → 409
    }
}
```

```java
public record OrderResponse(
        long id,
        OrderStatus status,
        BigDecimal total,               // ⚠ deprecated, giữ cho app cũ, sẽ bỏ ở v2
        BigDecimal totalAmount,
        String currency,                // "VND": tiền luôn đi kèm đơn vị
        OffsetDateTime createdAt,       // ISO-8601 có offset: "2026-12-11T15:42:17+07:00" (bài 46)
        long version) {}

public record OrderPage(List<OrderSummary> items, String nextCursor, boolean hasMore) {}
```

Exception nghiệp vụ được chuyển thành `ProblemDetail` ở một chỗ:

```java
@RestControllerAdvice
class ApiExceptionHandler {

    @ExceptionHandler(OrderNotCancellableException.class)
    ProblemDetail notCancellable(OrderNotCancellableException e) {
        var pd = ProblemDetail.forStatusAndDetail(HttpStatus.CONFLICT,
                "Order %d is already %s".formatted(e.orderId(), e.currentStatus()));
        pd.setType(URI.create("https://api.shop.vn/problems/order-not-cancellable"));
        pd.setTitle("Order cannot be cancelled");
        pd.setProperty("code", "ORDER_NOT_CANCELLABLE");
        pd.setProperty("currentStatus", e.currentStatus());
        return pd;
    }

    @ExceptionHandler(VersionMismatchException.class)
    ProblemDetail versionMismatch(VersionMismatchException e) {
        var pd = ProblemDetail.forStatusAndDetail(HttpStatus.PRECONDITION_FAILED,
                "Order was modified by someone else. Reload and try again.");
        pd.setProperty("code", "VERSION_MISMATCH");
        return pd;
    }
    // các handler còn lại: bài 15
}
```

Trả về `ProblemDetail` từ `@ExceptionHandler` thì Spring tự đặt `Content-Type: application/problem+json`. Muốn các lỗi có sẵn của Spring MVC (sai kiểu tham số, thiếu header, method không hỗ trợ) cũng theo format này thì bật `spring.mvc.problemdetails.enabled: true`.

Endpoint cũ không xóa ngay. Chúng được giữ lại một thời gian, gọi sang code mới, và trả thêm header báo sắp ngừng:

```java
@PostMapping("/api/getOrderList")
@Deprecated
public LegacyResponse<List<LegacyOrder>> legacyList(@RequestBody LegacyListRequest req, HttpServletResponse res) {
    res.setHeader("Deprecation", "@1798761600");                         // 2027-01-01, dạng epoch theo RFC 9745
    res.setHeader("Sunset", "Thu, 01 Jul 2027 00:00:00 GMT");
    legacyUsage.increment("getOrderList");                                 // đếm để biết khi nào xóa được
    return LegacyResponse.ok(...);
}
```

### Kiểm chứng: test hợp đồng, và để CI chặn thay đổi làm vỡ API

Test theo status code và format, không chỉ theo dữ liệu:

```java
@WebMvcTest(OrderController.class)
class OrderControllerTest {

    @Autowired MockMvc mvc;
    @MockitoBean OrderService orderService;
    @MockitoBean OrderQueryService orderQuery;

    @Test
    @WithMockAppUser(id = 1)
    void huyDonDaGiao_tra409_problemJson() throws Exception {
        when(orderService.cancel(eq(981L), eq(1L), any()))
                .thenThrow(new OrderNotCancellableException(981L, OrderStatus.SHIPPED));

        mvc.perform(post("/api/v1/orders/981/cancellation")
                        .contentType(MediaType.APPLICATION_JSON).content("""
                                {"reason": "Khách đổi ý"}"""))
                .andExpect(status().isConflict())
                .andExpect(content().contentType(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.code").value("ORDER_NOT_CANCELLABLE"))
                .andExpect(jsonPath("$.currentStatus").value("SHIPPED"));
    }

    @Test
    @WithMockAppUser(id = 1)
    void suaDiaChi_sai_IfMatch_tra412() throws Exception { ... }
}
```

`@WithMockAppUser` là annotation tự viết để đặt user giả vào `SecurityContext`, lược bỏ cho gọn.

Xuất tài liệu OpenAPI bằng springdoc (`springdoc-openapi-starter-webmvc-ui`), commit file `openapi.yaml` vào repo, và cho CI so sánh với bản trên nhánh `main` bằng công cụ như `oasdiff breaking`. PR nào xóa field, đổi kiểu, thêm field bắt buộc sẽ bị đánh dấu **trước khi merge**, chứ không phải lúc app cũ crash.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Bạn thiết kế REST API cho module đơn hàng thế nào?"*

> "Em bắt đầu từ tài nguyên: `/orders`, `/orders/{id}`, `/orders/{id}/items`, URL là danh từ số nhiều, method là động từ. Đọc thì `GET`, tạo thì `POST` trả `201` kèm `Location`. Hành động nghiệp vụ như hủy đơn, hoàn tiền thì em làm thành tài nguyên con như `POST /orders/{id}/cancellation`, chứ không cho `PATCH` đổi `status` tùy ý, vì mỗi chuyển trạng thái có quy tắc và tác dụng phụ riêng.
>
> Status code em dùng đúng nhóm: `4xx` là lỗi client, `5xx` là lỗi server, để monitoring và client hiểu được. Ví dụ `409` khi hủy đơn đã giao, `412` khi `If-Match` không khớp version, `404` cả khi đơn tồn tại nhưng không thuộc về user. Lỗi trả theo chuẩn Problem Details, Spring 6 có sẵn `ProblemDetail`, kèm một `code` ổn định để client xử lý. Danh sách thì phân trang bằng cursor, luôn có `limit` tối đa. `POST` tạo đơn thì có idempotency key.
>
> Về thay đổi, em coi API là hợp đồng. Thêm field thì được, còn đổi tên hay xóa field thì phải giữ song song và deprecate trước. Em versioning trong URL, và cho CI so sánh file OpenAPI để chặn thay đổi làm vỡ API. Ở dự án trước, chỉ đổi `total` thành `totalAmount` mà app cũ crash, vì API trả `200` cho mọi thứ và không có quy tắc tương thích ngược. Sau khi làm lại, team không còn sự cố nào kiểu đó."

---

## 6. Câu hỏi đào sâu

**"`PUT` khác `PATCH` thế nào?"**

> `PUT` thay **toàn bộ** tài nguyên bằng nội dung gửi lên: field nào không gửi thì coi như bị xóa hoặc về mặc định. `PUT` idempotent: gửi cùng nội dung bao nhiêu lần thì kết quả cũng vậy. `PATCH` sửa **một phần**, và không bắt buộc phải idempotent. Ví dụ JSON Patch có thao tác "thêm phần tử vào mảng", gọi 2 lần là thêm 2 lần. Nếu dùng JSON Merge Patch (RFC 7396) thì body là những field cần đổi, và `null` nghĩa là xóa field đó.
>
> Trong thực tế, em ít dùng `PUT` cho tài nguyên lớn như đơn hàng, vì client phải gửi đủ mọi field và dễ ghi đè nhầm. Em dùng `PATCH` cho từng nhóm field hợp lý như địa chỉ giao hàng, và luôn kèm `If-Match` để tránh ghi đè.

**"Đơn không thuộc về user thì trả `403` hay `404`?"**

> Em trả `404`. Trả `403` là đang xác nhận với người gọi rằng đơn đó **có tồn tại**, nên kẻ tấn công có thể dò ra id hợp lệ. Trả `404` thì với người không có quyền, đơn đó coi như không có. Còn `403` em dùng cho trường hợp lỗi là ở **vai trò**: user đã đăng nhập, biết rõ tài nguyên có tồn tại, nhưng vai trò không được làm hành động đó, ví dụ nhân viên kho gọi API hoàn tiền. Kiểm tra quyền sở hữu nên nằm ngay trong câu query: `WHERE id = :id AND user_id = :userId` (bài 57).

**"Hủy đơn nên là `DELETE /orders/981` không?"**

> Em không dùng `DELETE`, vì hủy đơn không phải xóa đơn. Sau khi hủy, đơn vẫn tồn tại, vẫn xem được, vẫn có lịch sử, và `GET /orders/981` vẫn trả `200` với `status = CANCELLED`. Theo ngữ nghĩa của `DELETE`, sau khi xóa thì `GET` phải trả `404`. Hủy đơn còn cần body (lý do hủy), có điều kiện, có tác dụng phụ như hoàn tiền và trả kho, nên `POST /orders/981/cancellation` thể hiện đúng hơn. `DELETE` em dùng cho những thứ thật sự biến mất, như xóa một sản phẩm khỏi giỏ hàng.

---

## 7. Ghi nhớ nhanh

- URL là **danh từ số nhiều**, method là động từ. Hành động nghiệp vụ là **tài nguyên con** (`POST /orders/{id}/cancellation`). **Không bao giờ** dùng `GET` để thay đổi dữ liệu.
- Status code **đúng nhóm** để monitoring và client hiểu: `201` + `Location`, `409` khi xung đột trạng thái, `412` khi `If-Match` lệch, `404` cho cả tài nguyên user không được thấy, `429` khi vượt giới hạn.
- Lỗi theo **RFC 9457 Problem Details** (`ProblemDetail` của Spring 6), kèm `code` ổn định cho máy đọc.
- Danh sách: bọc trong object, **cursor**, luôn có **`limit` tối đa**. Sửa dữ liệu: **`ETag`/`If-Match`** dựa trên `@Version`.
- Thay đổi API: **thêm thì được, đổi tên hay xóa thì không**. Giữ song song, deprecate (`Deprecation`, `Sunset`), version trong URL khi bắt buộc. CI so sánh OpenAPI để chặn thay đổi làm vỡ client.
