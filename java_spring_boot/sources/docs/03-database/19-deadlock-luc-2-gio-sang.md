---
title: "Log báo deadlock lúc 2 giờ sáng"
number: 19
read_time: 11
frequency: 4
level: Mid–Senior
description: "Đọc log `deadlock detected` của PostgreSQL, vì sao 2 transaction khóa dòng ngược thứ tự là đủ gây deadlock, `UPDATE ... WHERE id IN (...)` cũng có thể deadlock, và cách tránh: khóa theo thứ tự, transaction ngắn, retry đúng chỗ."
tags:
  - postgresql
  - transaction
  - locking
  - concurrency
---

# Bài 19: Log báo deadlock lúc 2 giờ sáng

> **Phần 3: Database** · Thời gian đọc: ~11 phút · Stack: Java 21, Spring Boot 3.x, Spring Data JPA (Hibernate 6), PostgreSQL, Spring Retry
>
> **Sau bài này bạn trả lời được:** Deadlock xảy ra thế nào? Đọc log deadlock của PostgreSQL ra sao? Làm sao để tránh, và retry khi gặp deadlock thế nào cho đúng?

---

## 1. Bối cảnh

Sàn thương mại điện tử có job đối soát chạy lúc 2 giờ sáng. Job này xử lý các giao dịch chuyển tiền nội bộ giữa các ví:

- **Phí sàn:** ví shop → ví sàn
- **Hoàn tiền khuyến mãi:** ví sàn → ví shop

Mỗi đêm có khoảng 200.000 giao dịch. Để chạy cho nhanh, job chia ra 8 thread song song. Từ khi tăng lên 8 thread, sáng nào cũng có vài chục giao dịch thất bại, và log ghi:

```
org.springframework.dao.CannotAcquireLockException: could not execute statement
  [ERROR: deadlock detected
  Detail: Process 18342 waits for ShareLock on transaction 9912841; blocked by process 18347.
  Process 18347 waits for ShareLock on transaction 9912839; blocked by process 18342.
  Hint: See server log for query details.
  Where: while updating tuple (1520,7) in relation "wallets"]
Caused by: org.postgresql.util.PSQLException: ERROR: deadlock detected
```

Code chuyển tiền:

```java
@Service
@RequiredArgsConstructor
public class TransferService {

    private final WalletRepository walletRepo;
    private final LedgerRepository ledgerRepo;

    @Transactional
    public void transfer(Long fromWalletId, Long toWalletId, BigDecimal amount) {
        walletRepo.debit(fromWalletId, amount);      // UPDATE wallets SET balance = balance - ? WHERE id = ?
        walletRepo.credit(toWalletId, amount);       // UPDATE wallets SET balance = balance + ? WHERE id = ?
        ledgerRepo.save(LedgerEntry.of(fromWalletId, toWalletId, amount));
    }
}
```

Mỗi câu `UPDATE` đã dùng `balance = balance - ?` để tránh lost update (bài 18). Nhìn qua không thấy gì sai cả.

---

## 2. Vì sao xảy ra: hai transaction khóa ngược thứ tự

`UPDATE` khóa dòng nó sửa, và giữ khóa đó **cho đến khi transaction kết thúc**. Giờ hai thread chạy song song:

- Thread 1: thu phí, chuyển shop **#7 → sàn #1**
- Thread 2: hoàn tiền, chuyển sàn **#1 → shop #7**

```
Transaction 1 (shop #7 → sàn #1)          Transaction 2 (sàn #1 → shop #7)
────────────────────────────────          ────────────────────────────────
UPDATE wallets ... id=7   ✓ khóa ví 7
                                          UPDATE wallets ... id=1   ✓ khóa ví 1
UPDATE wallets ... id=1   ⏳ chờ T2 nhả ví 1
                                          UPDATE wallets ... id=7   ⏳ chờ T1 nhả ví 7

              T1 chờ T2, T2 chờ T1 → không ai đi tiếp được → DEADLOCK
```

PostgreSQL không để hai bên chờ nhau mãi. Khi một câu lệnh đã chờ khóa quá `deadlock_timeout` (mặc định **1 giây**), PostgreSQL kiểm tra đồ thị "ai đang chờ ai". Nếu thấy vòng tròn thì nó **hủy một transaction** (ném `deadlock detected`), để transaction còn lại chạy tiếp.

Vì sao lúc chạy 1 thread thì không lỗi? Vì không có hai transaction nào chạy cùng lúc. Vì sao ví sàn #1 luôn dính? Vì giao dịch nào cũng đi qua ví sàn, nên đó là **dòng nóng**: càng nhiều thread thì càng hay va nhau.

### Đọc log deadlock

| Dòng log | Nghĩa |
|---|---|
| `Process 18342 waits for ShareLock on transaction 9912841; blocked by process 18347` | Tiến trình 18342 đang chờ transaction 9912841 (của 18347) kết thúc. Chờ khóa dòng hiện ra dưới dạng "chờ transaction đang giữ dòng đó", nên mới có chữ `ShareLock on transaction` |
| Dòng ngược lại | 18347 cũng đang chờ 18342 → vòng tròn |
| `while updating tuple (1520,7) in relation "wallets"` | Dòng gây tranh chấp nằm ở bảng `wallets`, vị trí vật lý (trang 1520, dòng 7) |
| `See server log for query details` | Log phía client không có câu SQL. Server log có thêm dòng `Process 18342: update wallets set balance=...` cho từng bên |

Server log còn cho biết **cả 2 câu SQL** của 2 bên. Nhìn 2 câu đó, bạn biết ngay hai luồng code nào đang khóa ngược nhau.

> Bật `log_lock_waits = on` ở PostgreSQL để log cả những lần chờ khóa lâu hơn `deadlock_timeout`, kể cả khi chưa thành deadlock. Đây là dấu hiệu báo trước rất tốt.

Quy tắc rút ra: **mọi luồng code khóa nhiều dòng phải khóa theo cùng một thứ tự.** Có thứ tự chung thì không thể có vòng tròn.

---

## 3. Các cách sửa

### Cách A: Khóa theo một thứ tự cố định (sửa tận gốc)

Không phụ thuộc vào chiều chuyển tiền, luôn khóa ví có `id` nhỏ hơn trước:

```java
// Trước: thứ tự khóa phụ thuộc chiều chuyển tiền
walletRepo.debit(fromWalletId, amount);
walletRepo.credit(toWalletId, amount);

// Sau: khóa cả 2 ví theo id tăng dần ngay đầu transaction, rồi mới cập nhật
@Lock(LockModeType.PESSIMISTIC_WRITE)
@Query("select w from Wallet w where w.id in :ids order by w.id")
List<Wallet> lockAllOrderById(Collection<Long> ids);
```

```
T1 (7 → 1): khóa ví 1, rồi ví 7
T2 (1 → 7): khóa ví 1 ⏳ chờ T1 ... T1 commit ... ✓ khóa ví 1, rồi ví 7
→ T2 chỉ phải chờ, không có vòng tròn
```

### Bẫy: `UPDATE ... WHERE id IN (...)` cũng có thể deadlock

```sql
-- Job A
UPDATE products SET reserved = reserved + 1 WHERE id IN (5, 9, 12);
-- Job B, cùng lúc
UPDATE products SET reserved = reserved - 1 WHERE id IN (12, 9, 5);
```

Thứ tự viết trong `IN (...)` **không** quyết định thứ tự khóa. PostgreSQL khóa dòng theo thứ tự nó quét được, mà thứ tự này phụ thuộc vào kế hoạch thực thi (index hay seq scan) và vị trí vật lý của dòng. Hai câu cập nhật nhiều dòng giao nhau vẫn có thể khóa ngược nhau.

Muốn chắc chắn thì khóa trước bằng `SELECT ... ORDER BY id FOR UPDATE`, rồi mới `UPDATE`. Hoặc sắp sẵn danh sách theo `id` rồi cập nhật từng dòng theo thứ tự đó.

### Cách B: Transaction ngắn, ít dòng

Deadlock chỉ xảy ra khi hai transaction cùng **giữ khóa** và cùng **chờ**. Giữ khóa càng ngắn thì khoảng thời gian có thể va nhau càng nhỏ:

- Không gọi API ngoài, không gửi email, không xử lý file trong transaction đang giữ khóa.
- Job xử lý hàng loạt thì commit theo từng giao dịch hoặc từng chunk nhỏ, không gom 10.000 giao dịch vào một transaction.
- Cập nhật dòng nóng (ví sàn) vào **cuối** transaction, để giữ khóa của nó ngắn nhất.

### Cách C: Retry, nhưng retry đúng chỗ

Kể cả khi đã sắp thứ tự, deadlock vẫn có thể đến từ nơi khác: khóa của foreign key, trigger, hay code của team khác. Deadlock là lỗi **tạm thời**: transaction bị hủy đã rollback sạch, chạy lại thường sẽ thành công. Vì vậy nên có retry, nhưng phải retry **cả transaction**, từ bên ngoài:

```java
@Service
@RequiredArgsConstructor
public class TransferJobStep {

    private final TransferService transferService;     // bean khác, có @Transactional

    @Retryable(
        retryFor = PessimisticLockingFailureException.class,     // cha của CannotAcquireLockException
        maxAttempts = 3,
        backoff = @Backoff(delay = 50, multiplier = 2, random = true))
    public void process(TransferCommand cmd) {
        transferService.transfer(cmd.from(), cmd.to(), cmd.amount());   // mỗi lần gọi là 1 transaction mới
    }
}
```

> Đừng bắt exception rồi chạy lại câu lệnh **bên trong** cùng transaction. Sau khi bị chọn làm "nạn nhân", transaction đó đã hỏng, mọi câu lệnh tiếp theo đều bị từ chối với lỗi `current transaction is aborted, commands ignored until end of transaction block`. Retry phải nằm ở tầng ngoài, sau khi transaction đã rollback xong. Cũng chỉ retry khi transaction **an toàn khi chạy lại**: nó không gửi email hay gọi API ngoài trước khi commit.

`random = true` thêm độ ngẫu nhiên vào thời gian chờ (jitter), để hai bên vừa va nhau không cùng retry đúng một lúc rồi lại va tiếp. Cần thêm `@EnableRetry` và dependency `spring-retry`.

### So sánh

| Cách | Hiệu quả | Khi nào |
|---|---|---|
| A. Khóa theo thứ tự cố định | Loại bỏ deadlock giữa các luồng code mình kiểm soát | Luôn áp dụng khi một transaction khóa từ 2 dòng trở lên |
| B. Transaction ngắn, ít dòng | Giảm xác suất va nhau | Luôn áp dụng, đặc biệt với job hàng loạt |
| C. Retry cả transaction | Tự phục hồi khi vẫn còn deadlock | Lớp bảo vệ cuối, không thay được A |
| Giảm số thread của job | Giảm va chạm, nhưng chậm hơn | Tạm thời, trong lúc sửa A |

---

## 4. Code sau khi sửa

```java
public interface WalletRepository extends JpaRepository<Wallet, Long> {

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("select w from Wallet w where w.id in :ids order by w.id")
    List<Wallet> lockAllOrderById(Collection<Long> ids);
}

@Service
@RequiredArgsConstructor
public class TransferService {

    private final WalletRepository walletRepo;
    private final LedgerRepository ledgerRepo;

    @Transactional
    public void transfer(Long fromId, Long toId, BigDecimal amount) {
        // ✓ Khóa cả 2 ví theo id tăng dần, bất kể chiều chuyển tiền
        Map<Long, Wallet> wallets = walletRepo.lockAllOrderById(List.of(fromId, toId)).stream()
                .collect(Collectors.toMap(Wallet::getId, Function.identity()));

        wallets.get(fromId).debit(amount);           // ném InsufficientBalanceException nếu không đủ
        wallets.get(toId).credit(amount);
        ledgerRepo.save(LedgerEntry.of(fromId, toId, amount));
    }   // commit → nhả cả 2 khóa
}
```

SQL sinh ra:

```sql
select w1_0.id, w1_0.balance, ... from wallets w1_0 where w1_0.id in (?, ?) order by w1_0.id for update
update wallets set balance=?, ... where id=?
update wallets set balance=?, ... where id=?
insert into ledger_entries ...
```

Lần này `UPDATE` ghi giá trị tính trong Java mà vẫn an toàn, vì 2 dòng đã bị khóa từ câu `SELECT ... FOR UPDATE`: không ai đọc chen vào giữa được.

### Kiểm chứng: cho hai chiều chuyển tiền đâm nhau

```java
@SpringBootTest
@Testcontainers
class TransferDeadlockTest {

    @Container @ServiceConnection
    static PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>("postgres:16-alpine");

    @Autowired TransferService transferService;
    @Autowired WalletRepository walletRepo;

    @Test
    void chuyen_tien_2_chieu_dong_thoi_khong_deadlock_va_khong_lech_tien() {
        // seed: ví 1 (sàn) và ví 7 (shop), mỗi ví 1.000.000
        var failures = new AtomicInteger();

        try (var executor = Executors.newVirtualThreadPerTaskExecutor()) {
            for (int i = 0; i < 1_000; i++) {
                boolean feeDirection = i % 2 == 0;
                executor.submit(() -> {
                    try {
                        if (feeDirection) transferService.transfer(7L, 1L, new BigDecimal("1000"));
                        else              transferService.transfer(1L, 7L, new BigDecimal("1000"));
                    } catch (PessimisticLockingFailureException e) {
                        failures.incrementAndGet();
                    }
                });
            }
        }

        assertThat(failures.get()).isZero();
        BigDecimal total = walletRepo.findAllById(List.of(1L, 7L)).stream()
                .map(Wallet::getBalance).reduce(BigDecimal.ZERO, BigDecimal::add);
        assertThat(total).isEqualByComparingTo("2000000");          // tổng tiền không đổi
    }
}
```

Test này không có retry, nên nó đo đúng việc sắp thứ tự có hiệu quả không. Với code cũ, `failures` thường là vài chục trên 1.000 lượt. Với code mới thì bằng 0. Trên production, sau khi sửa và giữ nguyên 8 thread, log không còn `deadlock detected` nào nữa. Retry vẫn được giữ lại làm lớp bảo vệ cuối.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Deadlock trong database xảy ra thế nào? Bạn xử lý ra sao?"*

> "Deadlock là khi hai transaction mỗi bên đang giữ một khóa mà bên kia cần, nên cả hai chờ nhau mãi. Trường hợp hay gặp nhất là hai transaction cập nhật cùng hai dòng nhưng theo thứ tự ngược nhau, ví dụ chuyển tiền A sang B và B sang A cùng lúc. PostgreSQL phát hiện vòng chờ sau `deadlock_timeout`, mặc định 1 giây, rồi hủy một bên với lỗi `deadlock detected`.
>
> Khi gặp, em đọc server log của PostgreSQL. Nó ghi rõ tiến trình nào chờ tiến trình nào và câu SQL của từng bên, từ đó tìm ra hai luồng code khóa ngược nhau. Cách sửa gốc là khóa theo một thứ tự cố định, ví dụ `SELECT ... ORDER BY id FOR UPDATE` để khóa hết các dòng cần dùng ngay đầu transaction. Em cũng giữ transaction ngắn, không gọi API ngoài trong lúc đang giữ khóa. Cuối cùng em thêm retry có backoff và jitter ở tầng ngoài transaction, vì deadlock là lỗi tạm thời và transaction bị hủy đã rollback sạch.
>
> Ở dự án trước, job đối soát ví chạy 8 thread lúc 2 giờ sáng, đêm nào cũng có vài chục deadlock giữa giao dịch thu phí và hoàn tiền, vì hai loại này đi qua ví sàn theo hai chiều ngược nhau. Em đổi sang khóa 2 ví theo id tăng dần, viết test Testcontainers cho hai chiều chạy đồng thời, và sau đó log không còn deadlock nữa."

---

## 6. Câu hỏi đào sâu

**"Deadlock khác gì chờ khóa lâu (lock wait timeout)?"**

> Deadlock là vòng tròn, không bên nào có thể đi tiếp. DB tự phát hiện và chủ động hủy một bên. Chờ khóa lâu thì không có vòng: có một transaction giữ khóa quá lâu (đang gọi API ngoài, hoặc bị treo), các transaction khác xếp hàng chờ. Nếu đặt `lock_timeout` thì câu lệnh bị hủy với lỗi `canceling statement due to lock timeout` (SQLState `55P03`). Nếu không đặt thì cứ chờ, giữ connection và làm cạn pool.
>
> Cách xử lý cũng khác nhau. Deadlock thì sửa thứ tự khóa. Chờ khóa lâu thì tìm transaction đang giữ khóa, bằng cách xem `pg_stat_activity` (cột `wait_event_type = 'Lock'`) kết hợp `pg_blocking_pids()`, và làm cho nó ngắn lại.

**"Không có `FOR UPDATE` nào, chỉ có `INSERT` thì có deadlock được không?"**

> Có. Ví dụ hai transaction cùng `INSERT` các dòng có unique key giao nhau, theo thứ tự ngược nhau: transaction sau phải chờ xem transaction trước commit hay rollback, để biết có vi phạm unique không. Foreign key cũng tạo khóa: `INSERT` một dòng con sẽ khóa dòng cha ở chế độ `FOR KEY SHARE`, có thể xung đột với transaction đang `UPDATE` hay `DELETE` dòng cha đó.
>
> Với MySQL InnoDB thì còn nhiều hơn: ở Repeatable Read nó dùng gap lock và next-key lock, khóa cả khoảng giữa các giá trị index, nên `INSERT` vào cùng khoảng rất dễ deadlock. Xem chi tiết bằng `SHOW ENGINE INNODB STATUS`, phần `LATEST DETECTED DEADLOCK`.

**"Dùng optimistic lock (`@Version`) thì hết deadlock không?"**

> Giảm, nhưng không hết. `@Version` không khóa lúc đọc, nhưng câu `UPDATE ... WHERE id = ? AND version = ?` lúc flush vẫn khóa dòng cho đến khi commit. Hai transaction flush hai dòng theo thứ tự ngược nhau vẫn có thể deadlock, chỉ là khoảng thời gian giữ khóa ngắn hơn nhiều, vì khóa chỉ bắt đầu từ lúc flush. Nguyên tắc sắp thứ tự vẫn áp dụng: Hibernate có `hibernate.order_updates=true` để sắp các câu `UPDATE` theo khóa chính khi flush.

---

## 7. Ghi nhớ nhanh

- **Deadlock** = hai transaction giữ khóa mà bên kia cần. Nguyên nhân hay gặp nhất là **khóa nhiều dòng theo thứ tự khác nhau**.
- PostgreSQL phát hiện sau `deadlock_timeout` (mặc định 1s) và hủy một bên. **Server log** ghi ai chờ ai và câu SQL của từng bên. Bật `log_lock_waits` để thấy sớm.
- Sửa gốc: **khóa theo thứ tự cố định** (`SELECT ... ORDER BY id FOR UPDATE`). `WHERE id IN (...)` **không** bảo đảm thứ tự khóa.
- Transaction ngắn, không gọi API ngoài khi đang giữ khóa. Dòng nóng cập nhật cuối cùng.
- Retry **cả transaction** từ bên ngoài, có backoff + jitter. Không retry bên trong transaction đã bị hủy.
