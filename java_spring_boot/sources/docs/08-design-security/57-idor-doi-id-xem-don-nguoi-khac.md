---
title: "Đổi 1024 thành 1023 trên URL, khách xem được đơn hàng của người khác"
number: 57
read_time: 11
frequency: 5
level: Mid
description: "IDOR: đã đăng nhập, đúng role, nhưng không ai kiểm tra bản ghi đó có phải của mình không. Lọc theo chủ sở hữu ngay trong query, `@PreAuthorize` với bean kiểm tra quyền, trả 403 hay 404, và cách viết test để endpoint mới không quên kiểm tra."
tags:
  - security
  - spring
  - authorization
---

# Bài 57: Đổi 1024 thành 1023 trên URL, khách xem được đơn hàng của người khác

> **Phần 8: Thiết kế code và bảo mật** · Thời gian đọc: ~11 phút · Stack: Java 21, Spring Boot 3.x, Spring Security 6, Spring Data JPA, JUnit 5
>
> **Sau bài này bạn trả lời được:** IDOR là gì, chặn thế nào? Authentication khác authorization ở đâu? Kiểm tra quyền theo dữ liệu trong Spring làm ra sao?

---

## 1. Bối cảnh

Một sáng thứ Ba, hộp thư hỗ trợ nhận email từ một khách hàng làm nghề kiểm thử:

> *"Tôi mở chi tiết đơn hàng của mình, URL là `/orders/1024`. Tôi thử sửa thành `1023` thì thấy tên, số điện thoại, địa chỉ của một người khác. Tôi chưa thử thêm, báo để các bạn sửa."*

Code của endpoint, nhìn qua thì đầy đủ: phải đăng nhập, phải có role `CUSTOMER`.

```java
@RestController
@RequestMapping("/api/orders")
@RequiredArgsConstructor
public class OrderController {

    private final OrderService orderService;

    @GetMapping("/{id}")
    @PreAuthorize("hasRole('CUSTOMER')")
    public OrderResponse get(@PathVariable Long id) {
        return orderService.get(id);                          // ✗ findById(id), không hỏi đơn của ai
    }

    @PutMapping("/{id}/address")
    @PreAuthorize("hasRole('CUSTOMER')")
    public OrderResponse changeAddress(@PathVariable Long id, @RequestBody ChangeAddressRequest req) {
        return orderService.changeAddress(id, req);          // ✗ sửa được địa chỉ giao hàng của đơn người khác
    }

    @GetMapping
    @PreAuthorize("hasRole('CUSTOMER')")
    public Page<OrderResponse> list(@RequestParam Long customerId, Pageable pageable) {
        return orderService.listByCustomer(customerId, pageable);   // ✗ customerId do client gửi lên
    }
}
```

Mở access log của gateway thì thấy người báo lỗi không phải người đầu tiên. Ba tuần trước, một tài khoản tạo xong là gọi `GET /api/orders/{id}` với khoảng 38.000 ID liên tiếp trong một đêm. Không có lỗi nào bị log, vì mọi request đều trả 200. Từ một bug, sự việc thành sự cố lộ dữ liệu cá nhân, phải báo cáo theo quy định và thông báo cho khách hàng.

---

## 2. Vì sao xảy ra: đã kiểm tra "ai", chưa kiểm tra "cái gì"

Lỗi này có tên là **IDOR** (Insecure Direct Object Reference): ứng dụng dùng ID do client gửi lên để lấy dữ liệu mà không kiểm tra người gọi có quyền với bản ghi đó không. Trong OWASP Top 10 (2021), nó thuộc nhóm **A01 Broken Access Control**, nhóm đứng đầu danh sách.

Một request đi qua ba lớp kiểm tra, và code trên mới làm hai:

```
GET /api/orders/1023   (token của user 77)

  ① Authentication: token hợp lệ không? Là ai?        → user 77              ✓ filter chain
  ② Role:           /api/orders cần ROLE_CUSTOMER?    → user 77 có           ✓ @PreAuthorize hasRole
  ③ Dữ liệu:        đơn 1023 có thuộc user 77 không?  → không ai hỏi         ✗
```

Spring Security lo rất tốt lớp ① và ②, nhưng **nó không biết gì về dữ liệu của bạn**. `hasRole('CUSTOMER')` chỉ trả lời "người này có phải khách hàng không", không trả lời "đơn này có phải của người này không". Lớp ③ là logic nghiệp vụ, phải tự viết.

Endpoint danh sách còn sai theo kiểu khác: `customerId` lấy từ query param. Server đang tin vào thông tin "tôi là ai" do chính client khai báo, trong khi thông tin đó đã có sẵn và đáng tin hơn trong token.

ID tự tăng làm việc khai thác dễ hơn (chỉ cần lặp `id - 1`), nhưng **không phải nguyên nhân**. Đổi sang UUID thì khó đoán hơn, nhưng ID vẫn lộ qua link chia sẻ, ảnh chụp màn hình, log, email.

Quy tắc rút ra: **Mọi endpoint nhận ID phải trả lời được câu hỏi "người gọi có quyền với chính bản ghi này không". Danh tính người gọi lấy từ token ở server, không lấy từ tham số của request.**

---

## 3. Cách sửa

### Cách 1 (mặc định): lọc theo chủ sở hữu ngay trong query

Thay vì lấy bản ghi rồi mới kiểm tra, đưa điều kiện sở hữu vào câu query. Bản ghi không thuộc về người gọi thì coi như không tồn tại.

Trước:

```java
Order order = orderRepository.findById(id).orElseThrow(OrderNotFoundException::new);
```

Sau:

```java
public interface OrderRepository extends JpaRepository<Order, Long> {
    Optional<Order> findByIdAndCustomerId(Long id, Long customerId);
    Page<Order> findByCustomerId(Long customerId, Pageable pageable);
}
```

```java
@GetMapping("/{id}")
public OrderResponse get(@PathVariable Long id, @AuthenticationPrincipal Jwt jwt) {
    Long customerId = Long.valueOf(jwt.getSubject());         // ✓ danh tính lấy từ token
    return orderService.getForCustomer(id, customerId);       // findByIdAndCustomerId → không có thì 404
}

@GetMapping
public Page<OrderResponse> list(@AuthenticationPrincipal Jwt jwt, Pageable pageable) {
    return orderService.listForCustomer(Long.valueOf(jwt.getSubject()), pageable);   // ✓ bỏ hẳn tham số customerId
}
```

Ưu điểm: chỉ một query, không quên được (không truyền `customerId` thì không gọi được method), và trả **404** cho đơn của người khác, kẻ dò ID không phân biệt được "đơn không tồn tại" với "đơn của người khác".

Với thao tác ghi, cách này càng quan trọng: lấy bản ghi theo chủ sở hữu trước, rồi mới sửa.

```java
@Transactional
public OrderResponse changeAddress(Long orderId, Long customerId, ChangeAddressRequest req) {
    Order order = orders.findByIdAndCustomerId(orderId, customerId)
            .orElseThrow(OrderNotFoundException::new);       // ✓ không phải đơn của mình thì dừng ở đây
    order.changeShippingAddress(req.address(), req.phone());
    return OrderResponse.from(order);
}
```

`ChangeAddressRequest` là một record chỉ có `address` và `phone`. Đừng bind request vào entity hay vào DTO có `customerId`, `status`, `totalAmount`: client gửi thêm field là sửa được những thứ không được phép sửa (lỗi **mass assignment**).

### Cách 2: quy tắc phức tạp, dùng `@PreAuthorize` với một bean kiểm tra quyền

Khi quyền không chỉ là "của tôi", ví dụ nhân viên của một shop trên sàn được xem đơn của shop mình, đưa logic vào một bean riêng và gọi từ `@PreAuthorize`:

```java
@Component("shopAccess")
@RequiredArgsConstructor
public class ShopAccess {

    private final ShopStaffRepository staff;

    public boolean isStaff(Long shopId, Authentication auth) {
        return staff.existsByShopIdAndUserId(shopId, Long.valueOf(auth.getName()));
    }
}
```

```java
@GetMapping("/api/shops/{shopId}/orders/{orderId}")
@PreAuthorize("@shopAccess.isStaff(#shopId, authentication)")   // ✓ người gọi có thuộc shop này không
public OrderResponse getShopOrder(@PathVariable Long shopId, @PathVariable Long orderId) {
    return orderService.getForShop(orderId, shopId);              // ✓ đơn này có thuộc shop này không
}
```

Endpoint này có **hai** ID trên URL, nên phải kiểm tra cả hai. Chỉ kiểm tra `shopId` mà lấy đơn bằng `findById(orderId)` thì nhân viên shop A vẫn đọc được đơn của shop B bằng cách giữ `shopId` của mình và đổi `orderId`. Đây là kiểu IDOR hay bị bỏ sót nhất.

Vài điều cần biết khi dùng cách này:

- Cần `@EnableMethodSecurity` trên một class cấu hình.
- `#shopId` lấy theo tên tham số, nên code phải được compile với cờ `-parameters`. Từ Spring 6.1, Spring không còn đọc tên tham số từ thông tin debug nữa. `spring-boot-starter-parent` đã bật sẵn cờ này. Dự án không dùng parent thì phải tự bật, hoặc dùng `@P("shopId")`.
- Với `JwtAuthenticationToken`, `authentication.getName()` mặc định là claim `sub`.
- `@PreAuthorize` không thỏa thì ném `AccessDeniedException`, trả **403**.

> `@PostAuthorize("returnObject.customerId == ...")` kiểm tra **sau** khi method chạy xong. Chấp nhận được cho thao tác chỉ đọc, nhưng đừng dùng cho thao tác ghi: lúc kiểm tra thì dữ liệu đã bị sửa. Còn `@PostFilter` để lọc danh sách thì tải hết rồi lọc trong bộ nhớ, làm hỏng phân trang. Danh sách luôn nên lọc trong query.

### Cách 3: dữ liệu nhiều tenant, để framework tự thêm điều kiện

Hệ thống B2B mà mọi bảng đều có `tenant_id` thì nhớ thêm điều kiện ở từng query rất dễ sót. Hibernate 6 có `@TenantId`: đánh dấu field, cung cấp một `CurrentTenantIdentifierResolver` đọc tenant từ token, Hibernate tự thêm điều kiện vào mọi query và tự gán giá trị khi insert. Cách này thay đổi kiến trúc khá nhiều, nên chỉ đáng làm khi toàn hệ thống là multi-tenant.

### So sánh nhanh

| | Lọc trong query | `@PreAuthorize` + bean | `@TenantId` |
|---|---|---|---|
| Dùng khi | Quyền là "của tôi" | Quyền có nhiều vai trò, quan hệ | Toàn hệ thống chia theo tenant |
| Response khi không có quyền | 404 | 403 | 404 |
| Số query | 1 | 1 kiểm tra quyền + 1 lấy dữ liệu | 1 |
| Rủi ro | Quên dùng method có lọc | Kiểm tra cha mà quên kiểm tra con | Query native bỏ qua filter |

---

## 4. Code sau khi sửa

```java
@RestController
@RequestMapping("/api/orders")
@PreAuthorize("hasRole('CUSTOMER')")
@RequiredArgsConstructor
public class OrderController {

    private final OrderService orderService;

    @GetMapping("/{id}")
    public OrderResponse get(@PathVariable Long id, @AuthenticationPrincipal Jwt jwt) {
        return orderService.getForCustomer(id, customerId(jwt));
    }

    @GetMapping
    public Page<OrderResponse> list(@AuthenticationPrincipal Jwt jwt, Pageable pageable) {
        return orderService.listForCustomer(customerId(jwt), pageable);
    }

    @PutMapping("/{id}/address")
    public OrderResponse changeAddress(@PathVariable Long id, @AuthenticationPrincipal Jwt jwt,
                                       @Valid @RequestBody ChangeAddressRequest req) {
        return orderService.changeAddress(id, customerId(jwt), req);
    }

    @PostMapping("/{id}/cancel")
    public OrderResponse cancel(@PathVariable Long id, @AuthenticationPrincipal Jwt jwt) {
        return orderService.cancel(id, customerId(jwt));
    }

    private static Long customerId(Jwt jwt) {
        return Long.valueOf(jwt.getSubject());
    }
}
```

```java
@Service
@RequiredArgsConstructor
@Transactional(readOnly = true)
public class OrderService {

    private final OrderRepository orders;

    public OrderResponse getForCustomer(Long orderId, Long customerId) {
        return OrderResponse.from(ownedBy(orderId, customerId));
    }

    public Page<OrderResponse> listForCustomer(Long customerId, Pageable pageable) {
        return orders.findByCustomerId(customerId, pageable).map(OrderResponse::from);
    }

    @Transactional
    public OrderResponse cancel(Long orderId, Long customerId) {
        Order order = ownedBy(orderId, customerId);
        order.cancel();
        return OrderResponse.from(order);
    }

    // ... changeAddress như mục 3

    private Order ownedBy(Long orderId, Long customerId) {
        return orders.findByIdAndCustomerId(orderId, customerId)
                .orElseThrow(() -> new BusinessException(ErrorCode.ORDER_NOT_FOUND));   // 404 theo format lỗi ở bài 15
    }
}
```

### Kiểm chứng: test ma trận "người này gọi vào dữ liệu của người kia"

Test chức năng thường chỉ kiểm tra user xem được đơn của chính mình, nên IDOR lọt qua. Cần thêm test theo hướng ngược lại, chạy cho **mọi endpoint nhận ID**:

```java
@SpringBootTest
@AutoConfigureMockMvc
@Sql("/seed/orders.sql")   // xóa rồi insert lại trước mỗi test: đơn 1001 của user 1, đơn 2002 của user 2
class OrderAccessControlTest {

    @Autowired MockMvc mockMvc;

    static Stream<Arguments> endpointsNhanId() {
        return Stream.of(
                Arguments.of(HttpMethod.GET, "/api/orders/2002", null),
                Arguments.of(HttpMethod.PUT, "/api/orders/2002/address", """
                        {"address":"12 Lê Lợi, Q1","phone":"0900000000"}"""),
                Arguments.of(HttpMethod.POST, "/api/orders/2002/cancel", null));
    }

    @ParameterizedTest
    @MethodSource("endpointsNhanId")
    void user1_khongTruyCapDuocDonCuaUser2(HttpMethod method, String url, String body) throws Exception {
        var req = request(method, url).with(customer("1"));
        if (body != null) req.contentType(MediaType.APPLICATION_JSON).content(body);

        mockMvc.perform(req).andExpect(status().isNotFound());
    }

    @Test
    void user2_xemDuocDonCuaMinh() throws Exception {
        mockMvc.perform(get("/api/orders/2002").with(customer("2")))
                .andExpect(status().isOk());
    }

    @Test
    void danhSach_chiCoDonCuaNguoiGoi_duGuiThemCustomerId() throws Exception {
        mockMvc.perform(get("/api/orders").param("customerId", "2").with(customer("1")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.content[*].id", everyItem(is(1001))));
    }

    @Test
    void nhanVienShopA_khongXemDuocDonCuaShopB_duGiuShopIdCuaMinh() throws Exception {
        // user 50 là nhân viên shop 10, đơn 3003 thuộc shop 20
        mockMvc.perform(get("/api/shops/10/orders/3003").with(staff("50")))
                .andExpect(status().isNotFound());
    }

    private static RequestPostProcessor customer(String userId) {
        return jwt().jwt(j -> j.subject(userId)).authorities(new SimpleGrantedAuthority("ROLE_CUSTOMER"));
    }

    private static RequestPostProcessor staff(String userId) {
        return jwt().jwt(j -> j.subject(userId)).authorities(new SimpleGrantedAuthority("ROLE_SHOP_STAFF"));
    }
}
```

Test cuối là trường hợp hai ID trên URL: `ShopAccess` cho qua vì user 50 đúng là nhân viên shop 10, nhưng `getForShop(3003, 10)` không tìm thấy đơn, nên trả 404.

Ngoài test, thêm một cảnh báo ở tầng vận hành: **một user nhận nhiều 404 hoặc 403 trong thời gian ngắn** là dấu hiệu đang có người dò ID. Ở bối cảnh trên, nếu có cảnh báo này thì đã phát hiện từ đêm đầu tiên.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Làm sao đảm bảo user chỉ xem được dữ liệu của chính mình?"*

> "Lỗi này gọi là IDOR, thuộc nhóm Broken Access Control, đứng đầu OWASP Top 10. Spring Security lo phần authentication và kiểm tra role, nhưng không biết bản ghi nào thuộc về ai, nên phần đó em phải tự làm.
>
> Cách mặc định của em là đưa điều kiện sở hữu vào query: `findByIdAndCustomerId` thay vì `findById`, với `customerId` lấy từ token chứ không lấy từ request. Không tìm thấy thì trả 404, để người dò không phân biệt được đơn không tồn tại với đơn của người khác. Với thao tác ghi cũng vậy: lấy bản ghi theo chủ sở hữu rồi mới sửa, và request DTO chỉ có những field được phép sửa. Khi quyền phức tạp hơn, ví dụ nhân viên shop xem đơn của shop, em dùng `@PreAuthorize` gọi một bean kiểm tra quyền, nhưng vẫn lọc đơn theo `shopId` trong query, vì URL có hai ID thì phải kiểm tra cả hai.
>
> Ở dự án trước, một endpoint chi tiết đơn chỉ có `hasRole('CUSTOMER')` và dùng `findById`, có tài khoản đã dò khoảng 38.000 đơn trong một đêm. Em sửa toàn bộ endpoint nhận ID theo cách trên, viết một bộ test ma trận cho user A gọi vào dữ liệu của user B, và thêm cảnh báo khi một user nhận nhiều 404 liên tiếp."

---

## 6. Câu hỏi đào sâu

**"User truy cập bản ghi không phải của mình thì trả 403 hay 404?"**

> Với dữ liệu riêng tư của từng người như đơn hàng, em trả 404: trả 403 là xác nhận "bản ghi này có tồn tại", giúp kẻ dò biết ID nào có dữ liệu. GitHub cũng làm vậy với repo private. 403 hợp lý khi người dùng biết rõ bản ghi tồn tại nhưng không đủ quyền thao tác, ví dụ nhân viên xem được đơn nhưng không được hoàn tiền. Quan trọng là thống nhất trong cả hệ thống và kiểm tra được bằng test.

**"Đổi ID tự tăng sang UUID có giải quyết được IDOR không?"**

> Không. UUID chỉ làm việc **đoán** ID khó hơn, không làm việc **kiểm tra quyền** xảy ra. ID vẫn lộ qua link chia sẻ, ảnh chụp màn hình, log, email gửi khách, lịch sử trình duyệt. Có UUID mà thiếu kiểm tra quyền thì chỉ cần có một ID bị lộ. Em coi UUID (hoặc ID công khai tách khỏi khóa chính) là lớp phòng thủ thêm, giúp chống dò hàng loạt và không lộ số lượng đơn, chứ không thay thế cho kiểm tra quyền.

**"Làm sao để endpoint mới viết sau này không quên kiểm tra quyền?"**

> Em dùng nhiều lớp. Ở code: repository cho dữ liệu của khách chỉ có các method nhận `customerId`, nên không có cách tắt. Ở cấu hình: `authorizeHttpRequests` để `anyRequest().denyAll()` ở cuối, endpoint mới không khai báo quyền thì bị chặn thay vì mở. Ở test: mỗi endpoint nhận ID phải có trong bộ test ma trận user A gọi vào dữ liệu user B, và checklist review PR có mục này. Ở vận hành: cảnh báo khi một user nhận nhiều 404/403 bất thường. Không lớp nào đủ một mình, nhưng gộp lại thì rất khó lọt.

---

## 7. Ghi nhớ nhanh

- **IDOR** = dùng ID từ client để lấy dữ liệu mà không kiểm tra người gọi có quyền với bản ghi đó. Thuộc **A01 Broken Access Control**.
- Authentication trả lời "ai", role trả lời "loại người dùng nào", còn **"bản ghi này có phải của người này không" là việc của bạn**.
- Mặc định: **`findByIdAndCustomerId`**, `customerId` lấy **từ token**, không có thì **404**. Danh sách lọc trong query, không dùng `@PostFilter`.
- Quyền phức tạp: `@PreAuthorize("@bean.check(#id, authentication)")`, cần `-parameters`. URL có hai ID thì **kiểm tra cả hai**.
- UUID không thay thế kiểm tra quyền. Viết **test ma trận** user A → dữ liệu user B cho mọi endpoint nhận ID, và cảnh báo khi một user nhận nhiều 404 liên tiếp.
