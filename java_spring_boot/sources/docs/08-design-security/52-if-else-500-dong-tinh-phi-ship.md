---
title: "Hàm if-else 500 dòng tính phí ship cho 5 hãng vận chuyển"
number: 52
read_time: 11
frequency: 4
level: Mid
description: "Thêm hãng thứ 6 thì vỡ phí ship của hãng cũ. Tách mỗi hãng thành một Strategy, để Spring gom chúng vào `EnumMap`, refactor mà phí không lệch một đồng, và khi nào `switch` là đủ."
tags:
  - design
  - design-pattern
  - spring
---

# Bài 52: Hàm `if-else` 500 dòng tính phí ship cho 5 hãng vận chuyển

> **Phần 8: Thiết kế code và bảo mật** · Thời gian đọc: ~11 phút · Stack: Java 21, Spring Boot 3.x, JUnit 5 + AssertJ
>
> **Sau bài này bạn trả lời được:** Strategy pattern là gì, áp dụng trong Spring thế nào? Open/Closed nghĩa là gì trong code thật? Khi nào một câu `switch` là đủ, không cần pattern?

---

## 1. Bối cảnh

Shop đang tích hợp 5 hãng vận chuyển: GHN, GHTK, Viettel Post, J&T, Ninja Van. Ticket mới: *"Thêm Ahamove cho đơn giao nội thành trong 2 giờ"*. Ước lượng 1 ngày, làm mất 4 ngày.

Release được 2 hôm thì CSKH báo:

> "Đơn GHTK nội thành hiện phí ship **0đ**. Shop đang chịu phí cho khách từ hôm thứ Ba."

Toàn bộ phí ship nằm trong một hàm (bảng giá trong bài là minh họa):

```java
@Service
public class ShippingFeeService {

    public BigDecimal calculate(String carrier, Order order) {
        BigDecimal fee = BigDecimal.ZERO;
        int weight = order.totalWeightGram();
        boolean innerCity = order.fromProvince().equals(order.toProvince());

        if ("GHN".equals(carrier)) {
            if (innerCity) {
                fee = weight <= 3_000 ? new BigDecimal("22000") : ...;
            } else {
                ...                                   // 80 dòng: vùng, cân nặng, hàng cồng kềnh
            }
            if (order.isCod()) fee = fee.add(...);
        } else if ("GHTK".equals(carrier) || "AHAMOVE".equals(carrier)) {   // "Ahamove giống GHTK" nên gộp
            if ("AHAMOVE".equals(carrier) && innerCity) {
                fee = ahamoveFee(order);
            } else if (!innerCity) {                  // ✗ trước đây là "else", sửa thành "else if"
                fee = ghtkInterProvinceFee(order);
            }
            // nhánh GHTK nội thành rơi mất → fee giữ nguyên 0
        } else if ("VTP".equals(carrier)) {
            ...                                       // 120 dòng
        } else if ("JT".equals(carrier)) {
            ...
        } else if ("NINJAVAN".equals(carrier)) {
            ...
        }

        if (order.isRemoteArea() && !"NINJAVAN".equals(carrier)) {   // phụ phí vùng xa, trừ 1 hãng
            fee = fee.add(...);
        }
        return fee;
    }
}
```

Diff của PR chỉ có khoảng 10 dòng, reviewer đọc thấy hợp lý và approve. Không ai nhìn lại 500 dòng xung quanh. Test có 6 case, không case nào là GHTK nội thành.

Mở lịch sử file ra thì thấy: 6 tháng có khoảng 14 PR sửa hàm này, 5 lần conflict khi merge.

---

## 2. Vì sao xảy ra: một hàm, 5 lý do để thay đổi

Mỗi hãng đổi bảng giá theo lịch riêng, không liên quan tới hãng khác. Nhưng mọi thay đổi đều đổ về cùng một chỗ:

```
     GHN đổi bảng giá ────────┐
    GHTK thêm phụ phí ────────┤
Viettel Post đổi vùng xa ─────┼──► ShippingFeeService.calculate()   ← 500 dòng, ai cũng phải sửa
     J&T đổi cách tính COD ───┤
  Thêm hãng mới (Ahamove) ────┘
```

Hệ quả:

- Muốn thêm **một** hãng thì phải sửa code đang chạy đúng cho **5** hãng khác. Đây là vi phạm **Open/Closed**: code nên *mở* cho việc mở rộng (thêm hãng) nhưng *đóng* với việc sửa đổi (không đụng logic hãng cũ).
- Biến `fee` dùng chung cho mọi nhánh, nên một nhánh quên gán là âm thầm ra 0. Compiler không báo gì.
- Muốn test một hãng thì phải hiểu cả hàm. Diff nhỏ không có nghĩa là rủi ro nhỏ.

Quy tắc rút ra: **khi code rẽ nhánh theo "loại" (hãng, kênh, phương thức thanh toán) và mỗi loại thay đổi độc lập, hãy để mỗi loại là một class riêng. Code gọi chỉ biết interface, không biết có bao nhiêu loại.**

Đó chính là **Strategy pattern**: một họ thuật toán cùng interface, chọn thuật toán lúc runtime.

Không phải `if-else` nào cũng xấu. Hai nhánh ổn định thì `if-else` vẫn là cách dễ đọc nhất. Vấn đề chỉ xuất hiện khi số nhánh tăng dần và mỗi nhánh có nhịp thay đổi riêng.

---

## 3. Các cách làm

### Cách A: Strategy, để Spring gom các strategy (nên dùng khi mỗi loại có logic riêng)

**Bước 1: Định nghĩa interface và kiểu dữ liệu đầu vào**

```java
public enum Carrier { GHN, GHTK, VIETTEL_POST, JT, NINJA_VAN, AHAMOVE }

public record ShipmentQuote(int weightGram, String fromProvince, String toProvince,
                            boolean cod, BigDecimal codAmount, BigDecimal orderValue) {
    public boolean innerCity() {
        return fromProvince.equals(toProvince);
    }
}

public interface ShippingFeeCalculator {
    Carrier carrier();                          // calculator này phục vụ hãng nào
    BigDecimal baseFee(ShipmentQuote quote);    // phí của hãng, chưa gồm chính sách của shop
}
```

Đổi `String carrier` sang `enum` ngay từ đầu. Chỉ riêng việc này đã chặn được lỗi gõ sai `"GHKT"`.

**Bước 2: Mỗi hãng một bean**

```java
@Component
class GhtkFeeCalculator implements ShippingFeeCalculator {

    @Override
    public Carrier carrier() { return Carrier.GHTK; }

    @Override
    public BigDecimal baseFee(ShipmentQuote q) {
        BigDecimal fee = q.innerCity() ? innerCityFee(q.weightGram()) : interProvinceFee(q);
        return q.cod() ? fee.add(codFee(q.codAmount())) : fee;
    }
    ...
}

@Component
class AhamoveFeeCalculator implements ShippingFeeCalculator {

    @Override
    public Carrier carrier() { return Carrier.AHAMOVE; }

    @Override
    public BigDecimal baseFee(ShipmentQuote q) {
        if (!q.innerCity()) {
            throw new UnsupportedShipmentException(Carrier.AHAMOVE, "chỉ giao nội thành");
        }
        ...
    }
}
```

Ahamove giờ là một class riêng. Thêm nó vào không đụng một dòng nào của GHTK.

**Bước 3: Inject `List`, dựng `EnumMap`, kiểm tra lúc khởi động**

Spring inject **mọi bean** implement `ShippingFeeCalculator` vào một `List`. Ta biến nó thành `Map` để tra theo hãng:

```java
@Service
public class ShippingFeeService {

    private final Map<Carrier, ShippingFeeCalculator> calculators;

    public ShippingFeeService(List<ShippingFeeCalculator> all) {
        var map = new EnumMap<Carrier, ShippingFeeCalculator>(Carrier.class);
        for (var c : all) {
            if (map.put(c.carrier(), c) != null) {
                throw new IllegalStateException("Có 2 calculator cho hãng " + c.carrier());
            }
        }
        var missing = EnumSet.allOf(Carrier.class);
        missing.removeAll(map.keySet());
        if (!missing.isEmpty()) {
            throw new IllegalStateException("Chưa có calculator cho: " + missing);
        }
        this.calculators = Collections.unmodifiableMap(map);
    }
}
```

Hai lần kiểm tra trong constructor thay cho việc compiler kiểm tra: thêm hằng `Carrier` mới mà quên viết calculator thì **app không khởi động được**, thay vì khách thấy phí 0đ lúc thanh toán.

> Spring cũng inject được thẳng `Map<String, ShippingFeeCalculator>`, với key là **tên bean** (`ghtkFeeCalculator`, `ahamoveFeeCalculator`). Cách này chạy được nhưng dễ vỡ: đổi tên class là đổi key, và request từ client gửi `"GHTK"` vẫn phải map sang tên bean. Để mỗi strategy tự khai báo `carrier()` thì rõ ràng hơn.

**Phần giống nhau giữa các hãng để ở đâu?**

Chính sách của shop, ví dụ *"miễn phí ship cho đơn nội thành từ 500.000đ"*, áp dụng cho mọi hãng. Đừng chép nó vào 6 strategy. Strategy chỉ chứa phần **khác nhau giữa các hãng**, còn phần chung nằm ở service gọi strategy:

```java
public BigDecimal calculate(Carrier carrier, ShipmentQuote q) {
    BigDecimal base = calculators.get(carrier).baseFee(q);         // phần khác nhau: theo hãng
    return shopPolicy.applyTo(base, q);                            // phần giống nhau: chính sách shop
}
```

### Cách B: `switch` trên enum (đủ dùng khi ít nhánh, ít thay đổi)

Nếu chỉ có 2–3 hãng, mỗi hãng vài dòng và cả năm không đổi, thì tạo 3 class là thừa. Java 21 có switch expression:

```java
BigDecimal baseFee(Carrier carrier, ShipmentQuote q) {
    return switch (carrier) {
        case GHN     -> ghnFee(q);
        case GHTK    -> ghtkFee(q);
        case AHAMOVE -> ahamoveFee(q);
    };
}
```

So với chuỗi `if-else` trên `String`, cách này có 2 lợi thế. Mỗi nhánh phải **trả về giá trị**, nên không còn chuyện nhánh quên gán `fee`. Và switch expression trên enum phải **phủ đủ mọi hằng** (hoặc có `default`), thêm hằng mới mà quên `case` là **compile lỗi**.

Đổi sang Strategy khi hàm bắt đầu phình ra, hoặc khi các hãng do nhiều người sửa song song.

### Cách C: Bảng giá trong DB (khi các hãng chỉ khác nhau ở **con số**)

Nhìn kỹ thì GHN, GHTK, J&T đều tính theo một kiểu: vùng × bậc cân nặng → giá. Chỉ có **số** là khác nhau, còn **logic** thì giống nhau. Viết 3 class cho chuyện này là sai công cụ:

```sql
CREATE TABLE shipping_rate (
    carrier          VARCHAR(20) NOT NULL,
    zone             VARCHAR(20) NOT NULL,      -- INNER_CITY, SAME_REGION, CROSS_REGION
    max_weight_gram  INT         NOT NULL,
    fee              NUMERIC(12, 0) NOT NULL,
    PRIMARY KEY (carrier, zone, max_weight_gram)
);
```

Lợi ích lớn nhất: hãng đổi bảng giá thì team vận hành cập nhật bảng, **không cần deploy**. Strategy chỉ dành cho hãng có logic khác hẳn, ví dụ Ahamove tính theo km và phải gọi API báo giá.

Thực tế hay kết hợp cả hai: một `TableRateCalculator` đọc bảng cho phần lớn hãng, cộng vài strategy riêng cho hãng đặc biệt.

> Strategy không xóa được việc rẽ nhánh. Nó gom việc chọn nhánh về **một chỗ duy nhất** (một lần tra `Map`), và tách thân của từng nhánh ra class riêng. Người hỏi "vậy if-else đi đâu?" là đang kiểm tra bạn có hiểu điều này không.

### Chọn cách nào

| Tình huống | Cách làm |
|---|---|
| 2–3 nhánh, logic ngắn, ít đổi | Cách B: switch expression trên enum |
| Mỗi loại có logic riêng, đổi độc lập, thường xuyên thêm loại mới | Cách A: Strategy + inject `List` |
| Các loại chỉ khác nhau ở con số (giá, ngưỡng, tỷ lệ) | Cách C: bảng cấu hình trong DB |
| Phần lớn chỉ khác số, vài loại có logic đặc biệt | Strategy mặc định đọc bảng + strategy riêng cho loại đặc biệt |

---

## 4. Code sau khi sửa

Dự án chọn cách A: logic của Ahamove và Viettel Post khác hẳn các hãng còn lại, và năm nay còn dự kiến thêm 2 hãng.

```java
public enum Carrier { GHN, GHTK, VIETTEL_POST, JT, NINJA_VAN, AHAMOVE }

public record ShipmentQuote(int weightGram, String fromProvince, String toProvince,
                            boolean cod, BigDecimal codAmount, BigDecimal orderValue) {
    public boolean innerCity() { return fromProvince.equals(toProvince); }
}

public interface ShippingFeeCalculator {
    Carrier carrier();
    BigDecimal baseFee(ShipmentQuote quote);
}

@Service
public class ShippingFeeService {

    private static final BigDecimal FREE_SHIP_THRESHOLD = new BigDecimal("500000");

    private final Map<Carrier, ShippingFeeCalculator> calculators;

    public ShippingFeeService(List<ShippingFeeCalculator> all) {
        var map = new EnumMap<Carrier, ShippingFeeCalculator>(Carrier.class);
        for (var c : all) {
            if (map.put(c.carrier(), c) != null) {
                throw new IllegalStateException("Có 2 calculator cho hãng " + c.carrier());
            }
        }
        var missing = EnumSet.allOf(Carrier.class);
        missing.removeAll(map.keySet());
        if (!missing.isEmpty()) {
            throw new IllegalStateException("Chưa có calculator cho: " + missing);
        }
        this.calculators = Collections.unmodifiableMap(map);
    }

    /** Phí khách phải trả: phí của hãng + chính sách chung của shop. */
    public BigDecimal calculate(Carrier carrier, ShipmentQuote q) {
        BigDecimal base = calculators.get(carrier).baseFee(q);
        boolean freeShip = q.innerCity() && q.orderValue().compareTo(FREE_SHIP_THRESHOLD) >= 0;
        return freeShip ? BigDecimal.ZERO : base;
    }
}

@Component
class GhtkFeeCalculator implements ShippingFeeCalculator { ... }      // ~40 dòng

@Component
class AhamoveFeeCalculator implements ShippingFeeCalculator { ... }   // ~50 dòng, có gọi API báo giá
// ... 4 hãng còn lại, mỗi hãng một file
```

### Kiểm chứng: phí ship không lệch một đồng sau refactor

Mục tiêu của refactor này không phải là code đẹp hơn, mà là **phí ship giữ nguyên** với mọi đơn cũ. Trước khi xóa hàm cũ, viết một *characterization test*: lấy khoảng 10.000 đơn thật của tháng trước (input + phí đã tính), rồi kiểm tra hàm mới cho ra đúng con số đó.

```csv
carrier,weightGram,fromProvince,toProvince,cod,codAmount,orderValue,expectedFee
GHN,1200,HCM,HCM,true,350000,350000,22000
GHTK,5400,HN,DN,false,0,1200000,61000
...
```

```java
class ShippingFeeRegressionTest {

    // Không cần Spring: tự dựng service với danh sách calculator
    ShippingFeeService service = new ShippingFeeService(List.of(
            new GhnFeeCalculator(), new GhtkFeeCalculator(), new ViettelPostFeeCalculator(),
            new JtFeeCalculator(), new NinjaVanFeeCalculator(), new AhamoveFeeCalculator(fakeQuoteClient())));

    @ParameterizedTest
    @CsvFileSource(resources = "/shipping/orders-2026-11.csv", numLinesToSkip = 1)
    void phiMoi_bangPhiCu(Carrier carrier, int weightGram, String from, String to,
                          boolean cod, BigDecimal codAmount, BigDecimal orderValue,
                          BigDecimal expectedFee) {
        var q = new ShipmentQuote(weightGram, from, to, cod, codAmount, orderValue);
        assertThat(service.calculate(carrier, q)).isEqualByComparingTo(expectedFee);
    }
}
```

Hai lưu ý khi làm characterization test:

- Lấy dữ liệu **trước** ngày release lỗi Ahamove, nếu không thì test sẽ "khóa" luôn cả cái bug phí 0đ.
- Mỗi dòng lệch phải được giải thích. Lệch do bug cũ thì ghi rõ vào PR và hỏi lại business, không âm thầm sửa trong lúc refactor.

Dùng `isEqualByComparingTo` thay vì `isEqualTo`: `new BigDecimal("22000")` và `new BigDecimal("22000.00")` khác `scale` nên `equals()` trả về `false`, dù cùng giá trị.

Sau refactor, PR thêm hãng thứ 7 trông như thế này:

```
 src/main/java/com/shop/shipping/Carrier.java                      |  2 +-
 src/main/java/com/shop/shipping/BestExpressFeeCalculator.java     | 41 +++++
 src/test/java/com/shop/shipping/BestExpressFeeCalculatorTest.java | 58 +++++++
```

Không đụng vào file nào của hãng cũ. Reviewer chỉ cần đọc đúng phần của hãng mới.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Bạn đã áp dụng design pattern nào trong dự án? Kể một ví dụ cụ thể."*

> "Pattern em dùng nhiều nhất là Strategy. Dự án trước có hàm tính phí ship khoảng 500 dòng `if-else` cho 5 hãng vận chuyển. Mỗi hãng đổi bảng giá theo lịch riêng, nhưng mọi thay đổi đều sửa cùng một hàm, nên thêm hãng Ahamove thì làm hỏng phí nội thành của GHTK, đơn ra phí 0đ.
>
> Em tách mỗi hãng thành một class implement chung interface `ShippingFeeCalculator`, có method `carrier()` để khai báo nó phục vụ hãng nào. Spring inject tất cả vào một `List`, em dựng thành `EnumMap` và kiểm tra ngay trong constructor: hãng nào trong enum chưa có calculator thì app không khởi động. Phần chính sách chung như freeship thì để ở service, không chép vào từng strategy.
>
> Để refactor an toàn, em viết characterization test với khoảng 10.000 đơn thật của tháng trước, đảm bảo hàm mới ra đúng từng đồng. Sau đó, thêm một hãng mới chỉ là thêm một class và một hằng enum. Nhưng em cũng không dùng Strategy cho mọi chỗ: hãng nào chỉ khác bảng giá thì em đưa vào bảng cấu hình trong DB, còn 2–3 nhánh ít đổi thì một câu switch expression là đủ."

---

## 6. Câu hỏi đào sâu

**"Strategy khác Factory thế nào?"**

> Factory trả lời câu hỏi *"tạo object nào"*. Strategy trả lời câu hỏi *"dùng thuật toán nào"*. Trong Spring, các strategy là bean singleton được container tạo sẵn lúc khởi động, nên mình không cần factory tạo mới mỗi lần. Phần còn lại chỉ là **chọn** strategy, bằng một `Map` tra theo key.
>
> Nhiều người viết thêm một `ShippingCalculatorFactory` với `switch` bên trong để trả về calculator. Như vậy là đưa `switch` quay lại, và thêm hãng mới vẫn phải sửa factory. `Map` dựng từ `List` inject vào thì không cần sửa gì.

**"Inject `List` thì các strategy theo thứ tự nào? Khi nào thứ tự quan trọng?"**

> Spring sắp xếp theo `@Order`, interface `Ordered` hoặc `@Priority` nếu bean có khai báo. Không khai báo thì thứ tự phụ thuộc vào thứ tự đăng ký bean, mình không nên dựa vào đó.
>
> Trong bài này thứ tự không quan trọng vì tra theo key. Thứ tự quan trọng với kiểu strategy "ai nhận thì xử lý": mỗi strategy có `supports(input)`, và mình chọn strategy **đầu tiên** trả về `true`. Spring MVC dùng đúng kiểu này với `HandlerMethodArgumentResolver`. Lúc đó phải gắn `@Order` rõ ràng, và đặt strategy tổng quát nhất ở cuối.

**"Một hãng cần gọi API bên ngoài để lấy giá thì thiết kế thế nào?"**

> Interface giữ nguyên. Strategy của hãng đó inject một HTTP client riêng và tự lo phần gọi API: timeout ngắn, có thể cache báo giá theo tuyến vài phút, và có phương án khi API lỗi, ví dụ trả về giá ước tính từ bảng giá cũ hoặc tạm ẩn hãng đó khỏi danh sách cho khách chọn. Các hãng khác không bị ảnh hưởng. Đây là lợi ích phụ của Strategy: lỗi của một hãng bị cô lập trong class của hãng đó. Phần timeout và circuit breaker nói kỹ ở bài 25.

---

## 7. Ghi nhớ nhanh

- **Strategy** = mỗi biến thể là một class cùng interface, chọn lúc runtime. Nó không xóa `if-else`, mà gom việc chọn về **một lần tra `Map`**.
- Trong Spring: mỗi strategy là một `@Component`, inject `List<Interface>`, dựng `EnumMap` theo key do strategy tự khai báo, **kiểm tra thiếu hoặc trùng ngay trong constructor**.
- Phần **khác nhau** giữa các loại nằm trong strategy. Phần **giống nhau** (chính sách chung) nằm ở service gọi strategy.
- Không phải lúc nào cũng cần Strategy: 2–3 nhánh ổn định thì dùng **switch expression trên enum** (thiếu `case` là compile lỗi). Chỉ khác nhau ở con số thì đưa vào **bảng cấu hình**.
- Refactor logic tính tiền: viết **characterization test** bằng dữ liệu thật, so sánh bằng `isEqualByComparingTo`.
