---
title: "Flash sale 100 sản phẩm mà bán ra 137 đơn"
number: 18
read_time: 12
frequency: 5
level: Mid–Senior
description: "Lost update khi đọc – kiểm tra – ghi ở tầng ứng dụng. Vì sao `synchronized` và Read Committed không cứu được, và so sánh `UPDATE` có điều kiện, `SELECT … FOR UPDATE`, `@Version`, isolation level cho bài toán trừ tồn kho."
tags:
  - postgresql
  - transaction
  - concurrency
  - locking
---

# Bài 18: Flash sale 100 sản phẩm mà bán ra 137 đơn

> **Phần 3: Database** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Spring Data JPA (Hibernate 6), PostgreSQL, Testcontainers
>
> **Sau bài này bạn trả lời được:** Lost update là gì? Optimistic lock và pessimistic lock khác nhau thế nào, khi nào dùng cái nào? Isolation level mặc định là gì, tăng isolation level có giải quyết được không?

---

## 1. Bối cảnh

0 giờ đêm, flash sale **100 tai nghe giá 99.000đ**. Sau 40 giây thì hết hàng. Sáng hôm sau, kế toán đối soát và thấy hệ thống đã tạo **137 đơn thành công**, trong khi kho chỉ có 100 cái. Tồn kho trong DB vẫn là `0`, trông rất "đúng".

Kết quả: phải hủy 37 đơn, gọi điện xin lỗi từng khách, tặng voucher bồi thường, và nhận một loạt đánh giá 1 sao.

Code đặt hàng:

```java
@Service
@RequiredArgsConstructor
public class FlashSaleService {

    private final ProductRepository productRepo;
    private final OrderRepository orderRepo;

    @Transactional
    public Order buy(Long userId, Long productId, int qty) {
        Product product = productRepo.findById(productId).orElseThrow();

        if (product.getStock() < qty) {                       // 1. kiểm tra
            throw new OutOfStockException(productId);
        }
        product.setStock(product.getStock() - qty);           // 2. trừ trong RAM

        return orderRepo.save(Order.create(userId, product, qty));
    }                                                          // 3. commit: Hibernate tự UPDATE
}
```

Code có `@Transactional`, có kiểm tra tồn kho, test tay ở local thì chạy đúng. Vậy 37 đơn thừa từ đâu ra?

---

## 2. Vì sao xảy ra: lost update

Bật log SQL thì thấy câu `UPDATE` mà Hibernate sinh ra lúc commit:

```sql
update products set name=?, price=?, stock=?, ... where id=?    -- stock = một con số cụ thể, ví dụ 0
```

Hibernate ghi **giá trị tuyệt đối** đã tính trong RAM, chứ không phải `stock = stock - 1`. Giờ cho 2 khách bấm mua cùng lúc khi kho còn **1** cái:

```
Transaction 1 (khách A)                    Transaction 2 (khách B)
───────────────────────                    ───────────────────────
SELECT stock → 1
                                           SELECT stock → 1          (T1 chưa commit, B vẫn thấy 1)
1 >= 1 ✓, tính stock = 0
                                           1 >= 1 ✓, tính stock = 0
UPDATE stock = 0, INSERT order, COMMIT
                                           UPDATE stock = 0, INSERT order, COMMIT
──────────────────────────────────────────────────────────────────────────────────
Kết quả: 2 đơn, stock = 0. Lần trừ của A bị B ghi đè mất.
```

Đây là **lost update**. Lúc 0 giờ, hàng nghìn request rơi vào cùng một dòng `products`, nên chuyện này không xảy ra 1 lần mà 37 lần.

### Vì sao `@Transactional` không chặn được

PostgreSQL mặc định chạy ở **Read Committed**: mỗi câu lệnh chỉ thấy dữ liệu đã commit. Mức này chặn được *dirty read* (đọc dữ liệu chưa commit), nhưng không chặn được việc hai transaction cùng đọc một giá trị cũ rồi cùng ghi đè. Transaction bảo đảm "tất cả hoặc không gì cả", chứ **không** tự xếp hàng các transaction chạy song song.

| Isolation level | Với PostgreSQL | Đọc – kiểm tra – ghi ở app |
|---|---|---|
| Read Committed (**mặc định** PostgreSQL) | Mỗi câu lệnh thấy dữ liệu đã commit tính đến lúc câu đó chạy | ✗ Lost update |
| Repeatable Read | Cả transaction thấy cùng một snapshot | ✓ Câu `UPDATE` thứ hai bị lỗi `could not serialize access due to concurrent update`, phải retry |
| Serializable | Kết quả như thể chạy lần lượt | ✓ Báo lỗi serialization (SQLState `40001`), phải retry |

> MySQL InnoDB mặc định là Repeatable Read, nhưng **không** báo lỗi như PostgreSQL: `SELECT` thường đọc snapshot, còn `UPDATE` ghi lên bản mới nhất, nên lost update kiểu trên vẫn xảy ra. Đừng nghĩ "MySQL mặc định RR nên an toàn".

Quy tắc rút ra: **kiểm tra và trừ phải là một thao tác nguyên tử tại DB**: hoặc gộp vào một câu `UPDATE` có điều kiện, hoặc khóa dòng trước khi đọc.

---

## 3. Các cách làm

### Cách sai hay gặp: `synchronized`

```java
@Transactional
public synchronized Order buy(...) { ... }        // ✗
```

Có 2 vấn đề:

1. Chạy 3 instance thì có 3 cái khóa riêng, không ai chặn ai.
2. Ngay cả khi chỉ có 1 instance, khóa được nhả khi method `buy` **trả về**. Nhưng commit lại xảy ra **sau đó**, trong proxy `@Transactional` (bài 08). Thread kế tiếp vào được method và đọc tồn kho cũ, trước khi transaction trước kịp commit.

### Cách A: `UPDATE` có điều kiện (nên dùng cho bài toán này)

Gộp "kiểm tra" và "trừ" vào một câu lệnh:

```java
public interface ProductRepository extends JpaRepository<Product, Long> {

    @Modifying
    @Query("update Product p set p.stock = p.stock - :qty where p.id = :id and p.stock >= :qty")
    int decreaseStock(Long id, int qty);
}
```

```java
@Transactional
public Order buy(Long userId, Long productId, int qty) {
    if (productRepo.decreaseStock(productId, qty) == 0) {      // ✓ 0 dòng bị sửa = hết hàng
        throw new OutOfStockException(productId);
    }
    return orderRepo.save(Order.create(userId, productId, qty));
}
```

Vì sao cách này đúng, kể cả ở Read Committed: `UPDATE` sẽ **khóa dòng**. Transaction thứ hai đến sau phải chờ. Khi transaction đầu commit, PostgreSQL **đánh giá lại điều kiện `WHERE`** trên phiên bản mới nhất của dòng: lúc này `stock = 0`, `0 >= 1` sai, nên câu lệnh sửa 0 dòng.

```
T1: UPDATE ... WHERE stock >= 1   → khóa dòng, stock 1 → 0
T2: UPDATE ... WHERE stock >= 1   → chờ khóa...
T1: COMMIT
T2: đánh giá lại trên dòng mới: 0 >= 1 ✗ → 0 rows → OutOfStockException
```

Ưu điểm: chỉ một câu lệnh, khóa giữ trong thời gian rất ngắn, không cần retry.

> Câu `update` JPQL đi thẳng xuống DB, bỏ qua persistence context. Nếu trong cùng transaction đã load entity `Product` từ trước thì entity đó vẫn giữ `stock` cũ. Dùng `@Modifying(clearAutomatically = true)`, hoặc đơn giản là đừng load entity trước khi trừ.

### Cách B: Pessimistic lock, `SELECT … FOR UPDATE`

Khi logic giữa lúc đọc và lúc ghi phức tạp, không gộp vào một câu `UPDATE` được. Ví dụ: kiểm tra mỗi khách chỉ được mua 2 cái, tính giá theo hạng thành viên, trừ cùng lúc nhiều trường.

```java
@Lock(LockModeType.PESSIMISTIC_WRITE)
@Query("select p from Product p where p.id = :id")
Optional<Product> findByIdForUpdate(Long id);           // sinh ra: select ... for update
```

```java
@Transactional
public Order buy(Long userId, Long productId, int qty) {
    Product product = productRepo.findByIdForUpdate(productId).orElseThrow();  // các transaction khác phải chờ ở đây
    checkPurchaseLimit(userId, productId, qty);
    product.decreaseStock(qty);                          // ném OutOfStockException nếu không đủ
    return orderRepo.save(Order.create(userId, productId, qty));
}
```

Mọi người mua cùng sản phẩm được xếp hàng ở câu `for update`. Đổi lại:

- Mỗi request đang chờ khóa vẫn **giữ một connection**. Lúc flash sale, vài trăm request chờ cùng một dòng là đủ làm cạn pool (bài 63).
- Phải giữ transaction thật ngắn: không gọi API ngoài trong lúc đang giữ khóa.
- Nên đặt `lock_timeout` cho DB (ví dụ `ALTER ROLE app_user SET lock_timeout = '3s'`) để không chờ vô hạn.

### Cách C: Optimistic lock, `@Version`

```java
@Entity
public class Product {
    @Version
    private Long version;
    ...
}
```

Hibernate tự thêm điều kiện version vào câu `UPDATE`:

```sql
update products set stock=?, version=6 where id=? and version=5
```

Nếu đã có người sửa trước (version không còn là 5), câu lệnh sửa 0 dòng và Spring ném `ObjectOptimisticLockingFailureException`. Không giữ khóa lúc đọc, nhưng **người đến sau thất bại và phải retry**.

Cách này hợp khi ít tranh chấp, ví dụ 2 admin cùng sửa thông tin sản phẩm. Với flash sale thì rất tệ: 1.000 người cùng đọc version 5, chỉ 1 người thắng, 999 người retry, rồi lại 998 người thất bại...

### Cách D: Tăng isolation level

```java
@Transactional(isolation = Isolation.REPEATABLE_READ)
```

Với PostgreSQL, code gốc sẽ không còn bán vượt nữa: transaction thứ hai bị lỗi `could not serialize access due to concurrent update`. Nhưng ứng dụng phải **bắt lỗi và retry cả transaction**, nên về bản chất giống optimistic lock, và với flash sale cũng gặp vấn đề retry hàng loạt như vậy. Hành vi này còn khác nhau giữa các DB (xem ghi chú về MySQL ở mục 2).

### Lưới an toàn cuối cùng: `CHECK` constraint

```sql
ALTER TABLE products ADD CONSTRAINT chk_products_stock_non_negative CHECK (stock >= 0);
```

Constraint này chặn mọi đường code trừ tồn kho xuống âm. Nhưng lưu ý: nó **không** bắt được lost update ở code gốc, vì cả hai transaction đều ghi `stock = 0`, một giá trị hợp lệ. Nó chỉ là lưới an toàn, không phải giải pháp.

### So sánh

| Cách làm | Ưu điểm | Nhược điểm | Khi nào chọn |
|---|---|---|---|
| A. `UPDATE ... WHERE stock >= qty` | Một câu lệnh, khóa rất ngắn, không retry | Chỉ hợp với logic đơn giản (trừ một con số) | Trừ tồn kho, trừ số dư, đếm lượt dùng voucher |
| B. `SELECT ... FOR UPDATE` | Chắc chắn, viết logic phức tạp thoải mái | Xếp hàng, giữ connection lúc chờ, dễ cạn pool | Logic nhiều bước giữa đọc và ghi, mức tranh chấp vừa phải |
| C. `@Version` | Không khóa khi đọc, phát hiện được ghi đè | Tranh chấp cao thì thất bại và retry hàng loạt | Ít tranh chấp: form sửa dữ liệu, admin |
| D. Repeatable Read / Serializable | Không phải sửa logic | Phải retry, hành vi khác nhau giữa các DB | Khi cần đảm bảo trên nhiều câu query phức tạp |

---

## 4. Code sau khi sửa

```java
public interface ProductRepository extends JpaRepository<Product, Long> {

    @Modifying(clearAutomatically = true)
    @Query("update Product p set p.stock = p.stock - :qty where p.id = :id and p.stock >= :qty")
    int decreaseStock(Long id, int qty);
}

@Service
@RequiredArgsConstructor
public class FlashSaleService {

    private final ProductRepository productRepo;
    private final OrderRepository orderRepo;

    @Transactional
    public Order buy(Long userId, Long productId, int qty) {
        if (productRepo.decreaseStock(productId, qty) == 0) {
            throw new OutOfStockException(productId);         // RuntimeException → rollback (bài 08)
        }
        return orderRepo.save(Order.create(userId, productId, qty));
        // Nếu INSERT order lỗi thì lần trừ kho ở trên cũng rollback theo
    }
}
```

```sql
-- V43__products_stock_check.sql
ALTER TABLE products ADD CONSTRAINT chk_products_stock_non_negative CHECK (stock >= 0);
```

### Kiểm chứng: bắn 500 request cùng lúc vào kho có 100 sản phẩm

Test đồng thời **phải chạy trên PostgreSQL thật**: H2 xử lý khóa và isolation khác hẳn (bài 60).

```java
@SpringBootTest
@Testcontainers
class FlashSaleConcurrencyTest {

    @Container
    @ServiceConnection
    static PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>("postgres:16-alpine");

    @Autowired FlashSaleService flashSale;
    @Autowired ProductRepository productRepo;
    @Autowired OrderRepository orderRepo;

    @Test
    void khong_ban_vuot_ton_kho_khi_500_nguoi_cung_mua() {
        Long productId = productRepo.save(Product.withStock("Tai nghe", 100)).getId();
        var success = new AtomicInteger();
        var outOfStock = new AtomicInteger();

        try (var executor = Executors.newVirtualThreadPerTaskExecutor()) {
            for (long userId = 1; userId <= 500; userId++) {
                long uid = userId;
                executor.submit(() -> {
                    try {
                        flashSale.buy(uid, productId, 1);
                        success.incrementAndGet();
                    } catch (OutOfStockException e) {
                        outOfStock.incrementAndGet();
                    }
                });
            }
        }

        assertThat(success.get()).isEqualTo(100);
        assertThat(outOfStock.get()).isEqualTo(400);
        assertThat(orderRepo.countByProductId(productId)).isEqualTo(100);
        assertThat(productRepo.findById(productId).orElseThrow().getStock()).isZero();
    }
}
```

Với code cũ, test này đỏ: số đơn thành công dao động khoảng 110–150 mỗi lần chạy, nhưng tồn kho vẫn là `0`, đúng như sự cố. Với code mới thì luôn đúng 100 đơn.

> `@ServiceConnection` có từ Spring Boot 3.1: Boot tự lấy URL, user, password từ container, không cần `@DynamicPropertySource`.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Flash sale bị bán vượt tồn kho. Bạn phân tích và xử lý thế nào?"*

> "Nguyên nhân thường là lost update. Code đọc tồn kho lên, kiểm tra trong Java, rồi ghi lại giá trị mới. Hai request đồng thời cùng đọc thấy còn 1, cùng trừ, và cùng ghi 0. `@Transactional` không chặn được, vì PostgreSQL mặc định chạy Read Committed, mức này chỉ chặn dirty read. `synchronized` cũng không được, vì có nhiều instance và commit xảy ra sau khi đã nhả khóa.
>
> Với bài toán trừ một con số, em dùng `UPDATE` có điều kiện: `set stock = stock - :qty where id = :id and stock >= :qty`, rồi kiểm tra số dòng bị sửa. Câu lệnh khóa dòng, và transaction đến sau sẽ đánh giá lại điều kiện sau khi transaction trước commit, nên không bao giờ trừ quá. Nếu logic giữa đọc và ghi phức tạp thì em dùng `SELECT ... FOR UPDATE`, nhớ đặt lock timeout và giữ transaction ngắn. Optimistic lock bằng `@Version` thì em dùng cho chỗ ít tranh chấp như form sửa dữ liệu, vì lúc flash sale nó gây retry hàng loạt.
>
> Ở dự án trước, một đợt flash sale 100 sản phẩm bán ra 137 đơn. Em đổi sang `UPDATE` có điều kiện, thêm `CHECK (stock >= 0)` làm lưới an toàn, và viết test Testcontainers bắn 500 request đồng thời vào kho 100 sản phẩm, kiểm tra đúng 100 đơn thành công."

---

## 6. Câu hỏi đào sâu

**"Optimistic lock và pessimistic lock khác nhau thế nào?"**

> Pessimistic lock giả định sẽ có tranh chấp, nên khóa dòng ngay từ lúc đọc (`FOR UPDATE`). Người khác muốn sửa phải chờ. Nó chắc chắn, nhưng tốn thời gian chờ và giữ connection, và nếu khóa nhiều dòng không theo thứ tự thì dễ deadlock (bài 19).
>
> Optimistic lock giả định ít tranh chấp, nên không khóa lúc đọc. Đến lúc ghi, nó kiểm tra version: nếu đã có người sửa trước thì ghi thất bại, và mình retry hoặc báo người dùng tải lại. Nó rẻ khi ít đụng nhau, nhưng tệ khi đụng nhiều.
>
> Ngoài ra, optimistic lock còn giải được một bài mà pessimistic không giải được: người dùng mở form lúc 9h, sửa lúc 9h15. Không thể giữ khóa DB suốt 15 phút, nhưng có thể gửi `version` lên cùng form để phát hiện có người đã sửa chen vào.

**"Cách A chỉ có một câu `UPDATE`, vậy nó có khóa gì không? Có deadlock được không?"**

> Có. `UPDATE` khóa dòng nó sửa cho đến khi transaction commit, chỉ là khóa đó giữ rất ngắn nếu transaction ngắn. Vì vậy mình vẫn phải giữ transaction gọn: trừ kho, tạo đơn, rồi commit, không gọi cổng thanh toán ở giữa.
>
> Deadlock có thể xảy ra khi một transaction trừ **nhiều** sản phẩm, ví dụ giỏ hàng có sản phẩm 1 và 2, còn một transaction khác trừ 2 rồi mới đến 1. Cách tránh là luôn trừ theo thứ tự `product_id` tăng dần. Bài 19 nói kỹ về chuyện này.

**"Flash sale có 100.000 người cùng bấm thì DB có chịu nổi không?"**

> Một dòng `products` thành điểm nóng: mọi `UPDATE` phải xếp hàng trên cùng một khóa dòng, và mỗi request đang chờ giữ một connection. Ở quy mô đó, em chặn bớt trước khi xuống DB. Tồn kho flash sale được nạp vào Redis, mỗi request chạy một lệnh `DECR` nguyên tử (hoặc Lua script để kiểm tra và trừ cùng lúc). Request nào nhận kết quả âm thì trả "hết hàng" ngay, không chạm DB. Chỉ khoảng 100 request thắng mới đi tiếp vào tạo đơn, có thể qua queue để làm mượt tải.
>
> Câu `UPDATE` có điều kiện ở DB vẫn giữ lại làm chốt chặn cuối, phòng khi Redis và DB lệch nhau. Kèm theo đó là job đối soát giữa Redis và DB sau đợt sale.

---

## 7. Ghi nhớ nhanh

- **Lost update** = 2 transaction cùng đọc giá trị cũ, cùng ghi đè. `@Transactional` + Read Committed (mặc định PostgreSQL) **không** chặn được. `synchronized` cũng không: nhiều instance, và commit xảy ra sau khi nhả khóa.
- Trừ một con số: **`UPDATE ... SET stock = stock - ? WHERE id = ? AND stock >= ?`**, rồi kiểm tra số dòng bị sửa.
- Logic phức tạp: **`SELECT ... FOR UPDATE`** (`@Lock(PESSIMISTIC_WRITE)`). Transaction ngắn, có `lock_timeout`.
- **`@Version`** cho chỗ ít tranh chấp (form, admin). Tranh chấp cao thì retry hàng loạt.
- `CHECK (stock >= 0)` là lưới an toàn. Test đồng thời phải chạy trên **DB thật** (Testcontainers).
