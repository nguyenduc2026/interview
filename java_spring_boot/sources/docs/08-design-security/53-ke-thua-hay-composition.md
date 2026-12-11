---
title: "Sửa class cha một dòng, khách nhận 9 tin OTP: interface, abstract class hay composition?"
number: 53
read_time: 11
frequency: 5
level: Mid
description: "Thêm retry vào class cha mà không biết class con đã tự retry. Vì sao kế thừa trói class con vào ruột của class cha, interface khác abstract class ở đâu, khi nào dùng template method, composition và sealed interface (Java 21)."
tags:
  - design
  - oop
  - java
---

# Bài 53: Sửa class cha một dòng, khách nhận 9 tin OTP: interface, abstract class hay composition?

> **Phần 8: Thiết kế code và bảo mật** · Thời gian đọc: ~11 phút · Stack: Java 21, Spring Boot 3.x, Spring Retry, JUnit 5 + Mockito
>
> **Sau bài này bạn trả lời được:** Interface khác abstract class thế nào, khi nào dùng cái nào? "Composition over inheritance" nghĩa là gì trong code thật? Sealed interface dùng khi nào?

---

## 1. Bối cảnh

Module gửi thông báo được viết từ 2 năm trước theo kiểu kế thừa:

```java
public abstract class AbstractNotificationSender {

    @Autowired protected TemplateRenderer renderer;
    @Autowired protected NotificationLogRepository logRepo;

    public void send(Notification n) {
        String content = renderer.render(n.template(), n.params());
        doSend(n.recipient(), content);
        logRepo.save(NotificationLog.sent(n, channel()));
    }

    protected abstract void doSend(String recipient, String content);
    protected abstract Channel channel();
}

@Component
public class SmsSender extends AbstractNotificationSender {

    @Autowired private SmsGatewayClient smsClient;

    @Override
    protected void doSend(String phone, String content) {
        for (int attempt = 1; ; attempt++) {          // nhà mạng hay timeout nên tự retry
            try {
                smsClient.send(phone, content);
                return;
            } catch (SmsTimeoutException e) {
                if (attempt == 3) throw e;
            }
        }
    }

    @Override protected Channel channel() { return Channel.SMS; }
}

@Component public class EmailSender extends AbstractNotificationSender { ... }
@Component public class ZaloSender  extends AbstractNotificationSender { ... }
```

Nhà cung cấp email hay lỗi tạm thời, nên một bạn thêm retry vào **class cha** để "mọi kênh đều được hưởng". Diff đúng một dòng:

```java
public void send(Notification n) {
    String content = renderer.render(n.template(), n.params());
    retryTemplate.execute(ctx -> { doSend(n.recipient(), content); return null; });   // + retry 3 lần
    logRepo.save(NotificationLog.sent(n, channel()));
}
```

Release chiều thứ Sáu. Sáng thứ Hai có 2 việc:

> CSKH: "Nhiều khách phàn nàn đăng nhập một lần mà nhận **5–9 tin OTP**, mã nào cũng khác nhau, không biết nhập mã nào."
>
> Kế toán: "Hóa đơn SMS cuối tuần tăng gần **gấp 3**."

Log của SMS gateway cho một số điện thoại:

```
08:15:02.114  POST /sms/send  phone=09xxxx123  → timeout after 5000ms
08:15:07.120  POST /sms/send  phone=09xxxx123  → timeout after 5000ms
08:15:12.125  POST /sms/send  phone=09xxxx123  → timeout after 5000ms
08:15:17.131  POST /sms/send  phone=09xxxx123  → timeout after 5000ms     ← class cha retry lần 2
...                                                                        (tổng cộng 9 lần)
```

Mỗi request đều timeout, nhưng tin nhắn **vẫn tới máy khách**. Gateway của nhà mạng xử lý chậm chứ không phải không xử lý.

---

## 2. Vì sao xảy ra: class con phụ thuộc vào "ruột" của class cha

Người sửa class cha nghĩ rằng `doSend()` gửi đúng một lần. Nhưng điều đó không được ghi ở đâu cả, và `SmsSender` đã tự retry từ trước:

```
AbstractNotificationSender.send()     retry 3 lần   ← mới thêm, ở class cha
  └─ SmsSender.doSend()               retry 3 lần   ← có từ trước, class cha không biết
       └─ smsClient.send()            → tối đa 3 × 3 = 9 lần gọi
```

Đây là bài toán kinh điển có tên **fragile base class**: sửa class cha một cách "an toàn" mà vẫn làm vỡ class con. Lý do là kế thừa không chỉ chia sẻ **hợp đồng** (method nào, nhận gì, trả gì), mà còn chia sẻ **cách cài đặt**: class cha gọi `doSend()` khi nào, mấy lần, trước hay sau khi ghi log. Class con viết dựa trên những chi tiết đó, nên class cha đổi chi tiết là class con hỏng. *Effective Java* gọi đây là việc kế thừa phá vỡ tính đóng gói.

Cùng hệ class này còn 2 dấu hiệu khác:

```java
@Component
public class PushSender extends AbstractNotificationSender {

    @Override
    public void send(Notification n) {            // push không cần render template phía server
        firebase.send(n.recipient(), n.params()); // nên override luôn send()
    }                                             // ✗ bỏ qua luôn phần ghi log (và giờ là cả retry)

    @Override
    protected void doSend(String r, String c) {
        throw new UnsupportedOperationException(); // ✗ class con "không làm được" việc của class cha
    }
}
```

- Class con phải ném `UnsupportedOperationException` cho một method của class cha: nó không thực sự **là một** `AbstractNotificationSender`. Đây là vi phạm Liskov Substitution (chữ L trong SOLID, bài 54).
- `send()` không có `final`, nên class con override được và bỏ qua toàn bộ khung xử lý.

### Interface và abstract class khác nhau ở đâu

Về mặt cú pháp, từ Java 8 hai thứ này đã gần nhau hơn nhiều:

| | Interface | Abstract class |
|---|---|---|
| Field instance (state) | Không, chỉ có hằng `static final` | Có |
| Constructor | Không | Có |
| Method có thân | `default`, `static`, `private` (từ Java 9) | Có, mọi access modifier, có thể `final` |
| Một class được dùng | **Nhiều** interface | **Một** class cha |
| Ý nghĩa | "Làm được việc gì" (hợp đồng) | "Là một loại gì" + dùng chung phần cài đặt |

Khác biệt thật sự nằm ở 2 dòng cuối. Interface chỉ ràng buộc **hợp đồng**. Abstract class ràng buộc cả **cách cài đặt**, và mỗi class chỉ có một cơ hội kế thừa.

Quy tắc rút ra: **muốn dùng chung code thì ưu tiên composition (inject một object làm việc đó). Chỉ kế thừa khi class con thực sự "là một" class cha, và class cha được thiết kế để kế thừa: khung xử lý cố định, có `final`, có ghi rõ class con được làm gì.**

---

## 3. Các cách sửa

### Cách A: Interface nhỏ + composition (nên dùng)

Tách ra: mỗi kênh chỉ làm **đúng một việc** là gửi nội dung đã có sẵn tới kênh đó, gửi **một lần**. Kênh không biết gì về template, retry hay ghi log:

```java
public interface ChannelSender {
    Channel channel();
    SendResult send(String recipient, RenderedMessage message);   // gửi đúng 1 lần, không retry
}

public record RenderedMessage(String subject, String body, Map<String, String> data) {}
```

Những việc dùng chung (render, retry, ghi log) chuyển lên một class **dùng** các sender, thay vì để các sender **kế thừa** nó:

```
Trước (kế thừa):                              Sau (composition):

AbstractNotificationSender                    NotificationDispatcher
  ├─ SmsSender    (+ retry riêng)               ├─ TemplateRenderer       (inject)
  ├─ EmailSender                                ├─ RetryTemplate          (inject, retry ở MỘT chỗ)
  ├─ ZaloSender                                 ├─ NotificationLogRepository
  └─ PushSender   (override send, bỏ log)       └─ Map<Channel, ChannelSender>
                                                     ├─ SmsSender    (chỉ gửi)
                                                     ├─ EmailSender  (chỉ gửi)
                                                     └─ PushSender   (chỉ gửi, dùng message.data())
```

Retry giờ nằm ở **đúng một chỗ**, ai đọc dispatcher cũng thấy. Push không cần template thì `RenderedMessage` chỉ có `data`, không phải override gì để né khung của class cha. Cách gom các sender vào `Map` giống hệt bài 52.

### Cách B: Abstract class vẫn đúng chỗ khi là template method có `final`

Kế thừa không sai trong mọi trường hợp. Nó hợp khi khung xử lý **cố định**, do chính team mình kiểm soát, và class con chỉ điền vài bước. Đó là **Template Method pattern**. Spring dùng nó ở `OncePerRequestFilter`: method `doFilter()` được khai báo `final`, bạn chỉ implement `doFilterInternal()`.

Ví dụ hợp lý trong dự án là khung import file (bài 36):

```java
public abstract class AbstractCsvImporter<T> {

    public final ImportResult run(InputStream in) {        // ✓ final: class con không phá được khung
        ...                                                // đọc từng chunk → parseRow → validate → saveBatch
    }

    protected abstract T parseRow(String[] columns);
    protected abstract void validate(T row, List<String> errors);
    protected abstract void saveBatch(List<T> rows);
}
```

Để abstract class không thành "fragile base class":

- Template method khai báo `final`.
- Các bước cho class con điền là `protected abstract`, ghi rõ trong Javadoc: được gọi khi nào, mấy lần, có được ném exception không.
- Không để field `protected` cho class con đọc ghi tùy ý. Cần gì thì truyền qua tham số.

### Cách C: Tập biến thể đóng thì dùng sealed interface + record (Java 21)

Quay lại vụ 9 tin OTP. Gốc rễ thứ hai là code coi **timeout** như **thất bại**, trong khi timeout nghĩa là *không biết* tin đã gửi hay chưa. Kết quả gửi có đúng 3 khả năng, và mình muốn compiler bắt xử lý đủ cả 3:

```java
public sealed interface SendResult {
    record Sent(String providerMessageId) implements SendResult {}
    record Rejected(String reason) implements SendResult {}        // số sai, bị chặn: retry vô ích
    record Unknown(String reason) implements SendResult {}         // timeout: có thể ĐÃ gửi, không retry
}
```

Các record nằm cùng file với interface nên không cần ghi `permits`. Code xử lý dùng switch pattern matching:

```java
NotificationStatus status = switch (result) {
    case SendResult.Sent s     -> NotificationStatus.SENT;
    case SendResult.Rejected r -> NotificationStatus.REJECTED;
    case SendResult.Unknown u  -> NotificationStatus.NEED_CHECK;   // job đối soát với nhà mạng sau
};
// Thêm một loại kết quả mới mà quên case → compile lỗi
```

Lỗi chắc chắn **chưa gửi** (kết nối bị từ chối, HTTP 503) thì sender ném `TransientSendException`, và chỉ lỗi này mới được retry.

So sánh với bài 52 để nhớ:

- **Strategy** (interface thường): tập biến thể **mở**, ai cũng thêm được implementation mới. Code gọi không cần biết có bao nhiêu loại.
- **Sealed interface**: tập biến thể **đóng**, biết trước đủ mọi loại. Code gọi phải xử lý từng loại, và compiler kiểm tra hộ.

### Chọn cách nào

| Bạn cần | Dùng |
|---|---|
| Nhiều class cùng làm được một việc, mỗi class làm một kiểu, sau này còn thêm loại mới | Interface (thường kèm Strategy) |
| Dùng chung một đoạn logic giữa nhiều class | Composition: tách đoạn đó thành class riêng rồi inject |
| Khung xử lý cố định, chỉ khác vài bước, cùng team kiểm soát | Abstract class + template method `final` |
| Tập biến thể cố định, muốn compiler kiểm tra đủ trường hợp | Sealed interface + record |
| Class con phải ném `UnsupportedOperationException` hoặc override để né khung của class cha | Dấu hiệu kế thừa sai, tách lại bằng composition |

---

## 4. Code sau khi sửa

```java
public class TransientSendException extends RuntimeException {    // lỗi chắc chắn CHƯA gửi
    public TransientSendException(String message, Throwable cause) { super(message, cause); }
}

@Component
@RequiredArgsConstructor
class SmsSender implements ChannelSender {

    private final SmsGatewayClient smsClient;

    @Override
    public Channel channel() { return Channel.SMS; }

    @Override
    public SendResult send(String phone, RenderedMessage message) {          // ✓ gửi 1 lần, không retry
        try {
            return new SendResult.Sent(smsClient.send(phone, message.body()));
        } catch (SmsTimeoutException e) {
            return new SendResult.Unknown("timeout");                        // có thể đã gửi
        } catch (SmsInvalidNumberException e) {
            return new SendResult.Rejected(e.getMessage());
        } catch (SmsGatewayUnavailableException e) {
            throw new TransientSendException("SMS gateway unavailable", e);  // chắc chắn chưa gửi
        }
    }
}

@Service
public class NotificationDispatcher {

    private final TemplateRenderer renderer;
    private final RetryTemplate retryTemplate;
    private final NotificationLogRepository logRepo;
    private final Map<Channel, ChannelSender> senders;

    public NotificationDispatcher(TemplateRenderer renderer, RetryTemplate notificationRetryTemplate,
                                  NotificationLogRepository logRepo, List<ChannelSender> all) {
        this.renderer = renderer;
        this.retryTemplate = notificationRetryTemplate;
        this.logRepo = logRepo;
        this.senders = toEnumMap(all);          // giống bài 52: kiểm tra thiếu/trùng kênh
    }

    public SendResult send(Notification n) {
        ChannelSender sender = senders.get(n.channel());
        RenderedMessage message = renderer.render(n);
        SendResult result = retryTemplate.execute(ctx -> sender.send(n.recipient(), message));
        logRepo.save(NotificationLog.of(n, result));
        return result;
    }
    ...
}

@Configuration
class NotificationConfig {

    @Bean
    RetryTemplate notificationRetryTemplate() {
        return RetryTemplate.builder()
                .maxAttempts(3)
                .exponentialBackoff(500, 2, 5_000)                 // 0,5s → 1s → ...
                .retryOn(TransientSendException.class)            // chỉ retry lỗi chắc chắn chưa gửi
                .build();
    }
}
```

`RetryTemplate` nằm trong thư viện `org.springframework.retry:spring-retry`. Nếu dự án đã có Resilience4j (bài 25) thì dùng `Retry` của Resilience4j cũng được. Điều quan trọng là retry chỉ ở **một tầng**.

### Kiểm chứng bằng test: đếm số lần gọi gateway

```java
class NotificationDispatcherTest {

    SmsGatewayClient smsClient = mock(SmsGatewayClient.class);
    NotificationDispatcher dispatcher = new NotificationDispatcher(
            new FakeTemplateRenderer(),
            RetryTemplate.builder().maxAttempts(3).noBackoff()
                    .retryOn(TransientSendException.class).build(),
            mock(NotificationLogRepository.class),
            List.of(new SmsSender(smsClient)));

    @Test
    void smsTimeout_khongRetry_chiGoiGatewayMotLan() {
        when(smsClient.send(any(), any())).thenThrow(new SmsTimeoutException());

        SendResult result = dispatcher.send(otpSms("0900000001"));

        assertThat(result).isInstanceOf(SendResult.Unknown.class);
        verify(smsClient, times(1)).send(any(), any());        // trước khi sửa: 9 lần
    }

    @Test
    void gatewayTamNgung_retryDung3Lan() {
        when(smsClient.send(any(), any()))
                .thenThrow(new SmsGatewayUnavailableException())
                .thenThrow(new SmsGatewayUnavailableException())
                .thenReturn("msg-123");

        SendResult result = dispatcher.send(otpSms("0900000001"));

        assertThat(result).isEqualTo(new SendResult.Sent("msg-123"));
        verify(smsClient, times(3)).send(any(), any());
    }
}
```

Dispatcher được dựng bằng `new`, không cần Spring context. Đây cũng là một lợi ích của composition: mọi thứ class cần đều đi qua constructor, test truyền bản giả vào là xong. Với bản kế thừa cũ, các field `@Autowired protected` của class cha buộc test phải dựng Spring context hoặc dùng reflection.

Sau khi deploy, theo dõi metric "số tin SMS gửi ra / số lần yêu cầu OTP". Tỷ lệ này về lại khoảng 1,0 (trước đó có lúc lên khoảng 2,8), hóa đơn SMS về mức bình thường.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Interface khác abstract class thế nào? Khi nào bạn dùng cái nào?"*

> "Về cú pháp, abstract class có state, có constructor, có method `final` hay `protected`. Interface thì không có state, từ Java 8 có thêm `default` method. Một class implement được nhiều interface nhưng chỉ kế thừa được một class. Còn về ý nghĩa, interface là hợp đồng, nói class đó *làm được gì*. Abstract class là quan hệ *là một*, và class con bị ràng buộc vào cả cách cài đặt của class cha.
>
> Vì vậy, em mặc định dùng interface cho các điểm mở rộng, và dùng composition khi muốn dùng chung logic. Abstract class em chỉ dùng cho template method: khung xử lý cố định, template method khai báo `final`, class con chỉ điền vài bước, giống `OncePerRequestFilter` của Spring.
>
> Ở dự án trước, module thông báo kế thừa từ một `AbstractNotificationSender`. Có bạn thêm retry vào class cha, không biết `SmsSender` đã tự retry trong class con, nên khách nhận tới 9 tin OTP. Em tách ra thành interface `ChannelSender` chỉ gửi đúng một lần, còn retry, render template và ghi log chuyển lên một dispatcher dùng các sender đó. Kết quả gửi em dùng sealed interface có 3 loại: đã gửi, bị từ chối, và không rõ do timeout. Loại cuối không retry, vì timeout không có nghĩa là chưa gửi."

---

## 6. Câu hỏi đào sâu

**"Java 8 có `default` method rồi, vậy còn cần abstract class không?"**

> Vẫn cần, vì `default` method không giải quyết được mọi thứ. Interface không có field instance, nên `default` method không giữ được state. Interface cũng không có constructor, và không khai báo được method `final`, nên không khóa được khung xử lý như template method.
>
> Mục đích chính của `default` method là để **thêm method vào interface cũ mà không làm vỡ các class đang implement nó**, ví dụ `Collection.removeIf()` hay `Collection.stream()` ở Java 8. Dùng `default` method để nhét logic dùng chung vào interface thì lại quay về vấn đề của kế thừa, chỉ là ở dạng khác.

**"Cho một ví dụ kế thừa sai ngay trong JDK hoặc Spring."**

> Ví dụ hay được nhắc nhất là `java.util.Stack extends Vector`. Vì kế thừa `Vector`, `Stack` có luôn `get(index)`, `add(index, e)`, `remove(index)`, nên code bên ngoài có thể chèn hoặc xóa phần tử ở giữa stack, phá vỡ tính chất LIFO. Javadoc của `Stack` cũng khuyên dùng `Deque` thay thế.
>
> Spring thì có một ví dụ tiến hóa: ngày xưa DAO hay kế thừa `JdbcDaoSupport` để có sẵn `getJdbcTemplate()`. Bây giờ cách phổ biến là inject thẳng `JdbcTemplate` qua constructor. Tức là đã chuyển từ kế thừa sang composition, và class DAO được tự do kế thừa thứ khác nếu cần.

**"Liskov Substitution là gì? Ném `UnsupportedOperationException` có phải lúc nào cũng vi phạm không?"**

> Liskov nói rằng chỗ nào dùng class cha thì thay bằng class con phải vẫn đúng, không làm sai hành vi mà code gọi trông đợi. `PushSender` ném `UnsupportedOperationException` ở `doSend()` là vi phạm, vì khung của class cha luôn gọi `doSend()`.
>
> Nhưng không phải lúc nào cũng vi phạm. `List.of(...).add(x)` cũng ném `UnsupportedOperationException`, vậy mà không bị coi là vi phạm. Lý do là Javadoc của `Collection` ghi rõ `add`, `remove` là *optional operations*, có thể ném exception này. Hợp đồng đã cho phép thì class con làm vậy là đúng hợp đồng. Liskov là về hợp đồng đã công bố, không phải về việc có ném exception hay không.

---

## 7. Ghi nhớ nhanh

- Interface = **hợp đồng** ("làm được gì"). Abstract class = **"là một"** + ràng buộc vào **cách cài đặt** của class cha. Một class: nhiều interface, một class cha.
- **Fragile base class**: sửa class cha "an toàn" vẫn làm vỡ class con, vì class con dựa vào chi tiết cài đặt (gọi khi nào, mấy lần).
- Dùng chung logic thì ưu tiên **composition**: tách thành class riêng rồi inject. Kế thừa chỉ cho **template method** có `final`, giống `OncePerRequestFilter`.
- Tập biến thể **đóng** thì dùng **sealed interface + record** để switch được compiler kiểm tra đủ case. Tập **mở** thì dùng interface thường (Strategy).
- Class con phải ném `UnsupportedOperationException` hoặc override để né khung của class cha → kế thừa sai (vi phạm Liskov).
- Retry chỉ ở **một tầng**, và **timeout không có nghĩa là thất bại**: đừng retry việc không idempotent khi chưa biết kết quả.
