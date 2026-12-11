---
title: "Import file 1 triệu dòng chạy 2 tiếng, lỗi một dòng là làm lại từ đầu"
number: 36
read_time: 12
frequency: 4
level: Mid
description: "Vì sao `saveAll()` chậm và `IDENTITY` làm hỏng batch insert. Đọc CSV dạng stream, batch upsert theo chunk, `COPY` vào bảng staging, file báo lỗi từng dòng."
tags:
  - import
  - batch
  - jdbc
  - postgresql
  - performance
---

# Bài 36: Import file 1 triệu dòng chạy 2 tiếng, lỗi ở dòng 734.512 là làm lại từ đầu

> **Phần 7: Bài toán thực tế ở dự án** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Spring Data JPA (Hibernate 6), PostgreSQL, Apache Commons CSV
>
> **Sau bài này bạn trả lời được:** Insert hàng triệu dòng nhanh thế nào? Vì sao `saveAll()` chậm? Vì sao `IDENTITY` làm hỏng batch insert? Validate và báo lỗi từng dòng khi import thế nào?

---

## 1. Bối cảnh

Mỗi tuần nhà cung cấp gửi một file CSV khoảng **1 triệu sản phẩm** (SKU, tên, giá, tồn kho). Admin upload file lên hệ thống: SKU đã có thì cập nhật, chưa có thì tạo mới.

Code import lúc đó:

```java
@Entity
public class Product {
    @Id @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;
    private String sku;
    private String name;
    private BigDecimal price;
    private int stock;
    ...
}

@PostMapping("/admin/products/import")
@Transactional
public ImportResult importProducts(@RequestParam MultipartFile file) throws IOException {
    List<String> lines = new String(file.getBytes(), UTF_8).lines().skip(1).toList();
    for (String line : lines) {
        String[] f = line.split(",");
        Product p = productRepo.findBySku(f[0]).orElseGet(Product::new);
        p.setSku(f[0]);
        p.setName(f[1]);
        p.setPrice(new BigDecimal(f[2]));
        p.setStock(Integer.parseInt(f[3]));
        productRepo.save(p);
    }
    return new ImportResult(lines.size());
}
```

Những chuyện đã xảy ra:

- **Lần 1:** Chạy được 1 tiếng 40 phút thì gặp lỗi:
  ```
  java.lang.NumberFormatException: Character , is neither a decimal digit number, decimal point, nor "e" notation exponential mark.
  ```
  Dòng 734.512 có giá `12,5` thay vì `12.5`. Toàn bộ transaction **rollback**: 1 tiếng 40 phút đổ sông đổ biển, và không ai biết còn bao nhiêu dòng lỗi khác.
- **Lần 2:** Một bạn bỏ `@Transactional` đi cho "đỡ rollback". Import chạy được một nửa thì lỗi, dữ liệu nằm lưng chừng nửa cũ nửa mới.
- **Lần 3:** Sản phẩm tên `"Áo thun, cổ tròn"` có dấu phẩy, `split(",")` cắt sai cột, giá bị gán vào tên.

---

## 2. Vì sao xảy ra

### Chậm: mỗi dòng là 2 lượt gọi DB

```
Mỗi dòng:   App ──SELECT by sku──► DB ──► App ──INSERT/UPDATE──► DB ──► App

1 triệu dòng × 2 lượt = 2 triệu lượt gọi qua mạng
```

Dù mỗi lượt chỉ mất khoảng 1–2ms, 2 triệu lượt đã tốn khoảng **35–70 phút chỉ để chờ mạng**, chưa tính thời gian DB xử lý. Có thêm 3 thứ làm chậm hơn nữa:

| Nguyên nhân | Giải thích |
|---|---|
| `GenerationType.IDENTITY` | ID do DB sinh khi INSERT, nên Hibernate phải **chạy INSERT ngay lập tức** để biết ID. Hibernate **tắt JDBC batching** cho entity dùng IDENTITY |
| Persistence context phình to | 1 triệu entity được giữ trong một transaction. Trước mỗi query `findBySku`, Hibernate có thể auto-flush, tức là dirty checking trên rất nhiều entity. **Càng về sau càng chậm** |
| Một transaction khổng lồ | Giữ lock và tạo version cũ (MVCC) suốt gần 2 tiếng. Lỗi một dòng là rollback tất cả |

### Sai: không có chiến lược xử lý lỗi

- `split(",")` không hiểu CSV: ô có dấu phẩy, dấu ngoặc kép hay xuống dòng đều làm cắt sai.
- Một dòng sai định dạng làm hỏng cả file. Không có danh sách dòng lỗi để người dùng sửa.
- `file.getBytes()` + `List<String>` thì toàn bộ file nằm trong RAM 2 lần.

> **Quy tắc: import lớn thì đọc file dạng stream, xử lý theo chunk, ghi theo batch. Validate từng dòng và ghi lại lỗi, không để một dòng hỏng phá cả file. Chạy lại bao nhiêu lần cũng phải cho cùng kết quả (idempotent).**

---

## 3. Các cách làm

### 3.1. Đọc file: stream bằng CSV parser thật

```java
// Trước
List<String> lines = new String(file.getBytes(), UTF_8).lines().toList();   // ✗ cả file trong RAM
String[] f = line.split(",");                                              // ✗ sai với "Áo thun, cổ tròn"

// Sau: Apache Commons CSV, đọc từng record từ InputStream
CSVFormat format = CSVFormat.DEFAULT.builder()
    .setHeader().setSkipHeaderRecord(true).setTrim(true).build();

try (var parser = format.parse(new InputStreamReader(in, UTF_8))) {
    for (CSVRecord rec : parser) {               // ✓ mỗi lần chỉ giữ 1 dòng
        String sku = rec.get("sku");             // ✓ lấy theo tên cột, hiểu được dấu ngoặc kép
        ...
    }
}
```

- File `.xlsx` cũng có vấn đề tương tự: `new XSSFWorkbook(file)` load toàn bộ vào RAM. Dùng thư viện đọc streaming như `com.github.pjfanning:excel-streaming-reader`.
- File rất lớn thì nên upload thẳng lên S3/MinIO bằng presigned URL (bài 44), rồi job đọc stream từ đó. Như vậy request upload không phải giữ file trên server.

### 3.2. Validate từng dòng, gom lỗi thành file

```java
public record ImportError(long line, String column, String value, String message) {}
```

Kết quả trả về cho admin là một file `errors.csv`:

```
line,column,value,message
734512,price,"12,5",Giá phải là số dạng 12.5
801233,sku,,SKU không được để trống
901877,sku,SP-001,Trùng SKU với dòng 12, lấy dòng sau
```

Admin sửa đúng những dòng lỗi rồi upload lại, không cần dò cả triệu dòng.

**Câu hỏi cần chốt với nghiệp vụ trước khi code:** dòng lỗi thì **bỏ qua** dòng đó và import phần còn lại, hay **không import gì cả** nếu có bất kỳ lỗi nào? Hai chính sách này dẫn đến hai thiết kế khác nhau (xem mục 6).

### 3.3. Ghi DB theo batch

**Cách A: Vẫn dùng JPA, nhưng bật batch cho đúng**

```yaml
spring:
  datasource:
    url: jdbc:postgresql://localhost:5432/shop?reWriteBatchedInserts=true   # driver gộp batch thành INSERT nhiều VALUES
  jpa:
    properties:
      hibernate:
        jdbc.batch_size: 1000
        order_inserts: true
        order_updates: true
```

```java
// Trước: IDENTITY → Hibernate không thể batch
@GeneratedValue(strategy = GenerationType.IDENTITY)

// Sau: SEQUENCE + pooled optimizer → Hibernate lấy sẵn ID theo lô, rồi gom INSERT thành batch
@GeneratedValue(strategy = GenerationType.SEQUENCE, generator = "product_seq")
@SequenceGenerator(name = "product_seq", sequenceName = "product_seq", allocationSize = 100)
```

Sau mỗi chunk thì `flush()` và `clear()` EntityManager để persistence context không phình to. Muốn upsert thì vẫn phải biết SKU nào đã tồn tại: lấy 1 query `findBySkuIn(skusOfChunk)` cho cả chunk, không gọi `findBySku` từng dòng.

> `allocationSize` của `@SequenceGenerator` phải khớp với `INCREMENT BY` của sequence trong DB, nếu không Hibernate 6 sẽ báo lỗi hoặc sinh ID trùng.

**Cách B: `JdbcTemplate.batchUpdate` + upsert của PostgreSQL (nên dùng cho import)**

```sql
INSERT INTO product (sku, name, price, stock, updated_at)
VALUES (?, ?, ?, ?, now())
ON CONFLICT (sku) DO UPDATE
SET name = EXCLUDED.name, price = EXCLUDED.price, stock = EXCLUDED.stock, updated_at = now()
```

Không cần SELECT trước, không cần persistence context, chạy lại bao nhiêu lần cũng cho cùng kết quả. Cần có `UNIQUE (sku)`.

> **Bẫy trùng SKU trong cùng file:** khi bật `reWriteBatchedInserts`, nếu 2 dòng cùng SKU rơi vào cùng một câu INSERT nhiều VALUES thì PostgreSQL báo `ON CONFLICT DO UPDATE command cannot affect row a second time`. Vì vậy phải **khử trùng trong mỗi chunk** trước khi ghi.

**Cách C: `COPY` vào bảng staging rồi gộp bằng SQL (nhanh nhất)**

```sql
-- Toàn cột TEXT → COPY không bao giờ fail vì sai kiểu dữ liệu
-- line_no tự tăng theo thứ tự COPY nạp vào, tức là theo thứ tự dòng trong file
CREATE UNLOGGED TABLE product_staging (
    line_no BIGINT GENERATED ALWAYS AS IDENTITY,
    sku TEXT, name TEXT, price TEXT, stock TEXT
);
```

```java
CopyManager copy = connection.unwrap(PGConnection.class).getCopyAPI();
copy.copyIn("COPY product_staging (sku, name, price, stock) FROM STDIN WITH (FORMAT csv, HEADER true)", reader);
```

`UNLOGGED`: không ghi WAL nên nạp nhanh hơn. Đổi lại, dữ liệu mất khi DB crash, nhưng với bảng tạm thì không sao.

```sql
-- Validate bằng SQL, ghi lỗi
INSERT INTO import_error (line, column_name, value, message)
SELECT line_no, 'price', price, 'Giá không hợp lệ'
FROM product_staging WHERE price !~ '^\d+(\.\d+)?$';

-- Gộp các dòng hợp lệ vào bảng thật, trong một câu lệnh duy nhất
INSERT INTO product (sku, name, price, stock, updated_at)
SELECT DISTINCT ON (sku) sku, name, price::numeric, stock::int, now()
FROM product_staging
WHERE line_no NOT IN (SELECT line FROM import_error)
ORDER BY sku, line_no DESC                              -- trùng SKU thì lấy dòng sau cùng
ON CONFLICT (sku) DO UPDATE SET name = EXCLUDED.name, price = EXCLUDED.price,
                                stock = EXCLUDED.stock, updated_at = now();
```

`COPY` là cách nạp dữ liệu nhanh nhất vào PostgreSQL. Bước gộp cuối cùng là một câu lệnh, nên **all-or-nothing** rất tự nhiên. Đổi lại, logic validate nằm trong SQL, khó viết và khó test hơn Java.

### 3.4. Chạy dạng job, có tiến độ, chạy lại được

Giống bài 35: `POST /imports` → lưu file → tạo `import_job` → trả `202` → worker xử lý, cập nhật số dòng đã xử lý → admin xem tiến độ và tải `errors.csv`.

Upsert theo SKU làm cho cả job **idempotent**: lỗi giữa chừng hay server restart thì chạy lại từ đầu vẫn đúng.

### So sánh các cách làm

| Cách làm | Ưu điểm | Nhược điểm | Khi nào chọn |
|---|---|---|---|
| `findBySku` + `save()` từng dòng (code ban đầu) | Dễ viết | 2 lượt gọi mỗi dòng, IDENTITY chặn batch, persistence context phình | Dưới vài nghìn dòng |
| JPA batch (SEQUENCE + `batch_size` + flush/clear) | Giữ được entity, validation, callback của JPA | Cấu hình dễ sai, vẫn tốn RAM và CPU hơn JDBC | Vài chục nghìn dòng, có logic domain phức tạp gắn với entity |
| **`JdbcTemplate.batchUpdate` + `ON CONFLICT`** | Nhanh, ít code, idempotent, báo lỗi từng dòng bằng Java | Viết SQL tay, bỏ qua lifecycle của JPA | Đa số các bài toán import hàng trăm nghìn đến vài triệu dòng |
| `COPY` + staging + gộp bằng SQL | Nhanh nhất, all-or-nothing tự nhiên | Logic nằm trong SQL, chỉ có ở PostgreSQL | Hàng triệu dòng trở lên, migrate dữ liệu, cần nạp xong trong vài phút |
| Spring Batch | Có sẵn chunk, skip policy, restart từ chỗ lỗi, lưu lịch sử job | Nặng, nhiều khái niệm phải học | Import định kỳ, nhiều nguồn, cần restart và theo dõi chuyên nghiệp |

---

## 4. Code sau khi sửa

Cách B: đọc stream + validate từng dòng + batch upsert theo chunk, mỗi chunk một transaction.

### Parse và validate một dòng

```java
public record ProductRow(long line, String sku, String name, BigDecimal price, int stock) {}

public sealed interface RowResult {
    record Ok(ProductRow row) implements RowResult {}
    record Invalid(List<ImportError> errors) implements RowResult {}
}

public final class ProductRowParser {

    public static RowResult parse(long line, CSVRecord rec) {
        var errors = new ArrayList<ImportError>();

        String sku = rec.get("sku");
        if (sku.isBlank() || sku.length() > 50) {
            errors.add(new ImportError(line, "sku", sku, "SKU bắt buộc, tối đa 50 ký tự"));
        }

        String name = rec.get("name");
        if (name.isBlank()) errors.add(new ImportError(line, "name", name, "Tên không được để trống"));

        BigDecimal price = null;
        try {
            price = new BigDecimal(rec.get("price"));
            if (price.signum() <= 0) errors.add(new ImportError(line, "price", rec.get("price"), "Giá phải lớn hơn 0"));
        } catch (NumberFormatException e) {
            errors.add(new ImportError(line, "price", rec.get("price"), "Giá phải là số dạng 12.5"));
        }

        Integer stock = null;
        try {
            stock = Integer.valueOf(rec.get("stock"));
            if (stock < 0) errors.add(new ImportError(line, "stock", rec.get("stock"), "Tồn kho không được âm"));
        } catch (NumberFormatException e) {
            errors.add(new ImportError(line, "stock", rec.get("stock"), "Tồn kho phải là số nguyên"));
        }

        return errors.isEmpty()
            ? new RowResult.Ok(new ProductRow(line, sku, name, price, stock))
            : new RowResult.Invalid(errors);      // ✓ trả về TẤT CẢ lỗi của dòng, không chỉ lỗi đầu tiên
    }
}
```

### Service import

```java
@Service
@RequiredArgsConstructor
@Slf4j
public class ProductImportService {

    private static final int CHUNK_SIZE = 1_000;
    private static final CSVFormat FORMAT = CSVFormat.DEFAULT.builder()
        .setHeader().setSkipHeaderRecord(true).setTrim(true).build();
    private static final String UPSERT = """
        INSERT INTO product (sku, name, price, stock, updated_at)
        VALUES (?, ?, ?, ?, now())
        ON CONFLICT (sku) DO UPDATE
        SET name = EXCLUDED.name, price = EXCLUDED.price, stock = EXCLUDED.stock, updated_at = now()
        """;

    private final JdbcTemplate jdbc;
    private final TransactionTemplate tx;
    private final ImportJobRepository jobRepo;

    public ImportReport run(UUID jobId, InputStream in, ErrorCsvWriter errors) throws IOException {
        var chunk = new LinkedHashMap<String, ProductRow>();   // key = sku → tự khử trùng trong chunk
        long line = 1;                                          // dòng 1 là header (giả sử không có ô nhiều dòng)
        long imported = 0, invalid = 0;

        try (var parser = FORMAT.parse(new InputStreamReader(in, StandardCharsets.UTF_8))) {
            for (CSVRecord rec : parser) {
                line++;
                switch (ProductRowParser.parse(line, rec)) {
                    case RowResult.Ok(ProductRow row) -> {
                        ProductRow prev = chunk.put(row.sku(), row);
                        if (prev != null) {
                            errors.write(new ImportError(row.line(), "sku", row.sku(),
                                "Trùng SKU với dòng " + prev.line() + ", lấy dòng sau"));
                        }
                    }
                    case RowResult.Invalid(List<ImportError> es) -> {
                        es.forEach(errors::write);
                        invalid++;
                    }
                }

                if (chunk.size() == CHUNK_SIZE) {
                    imported += flush(chunk);
                    jobRepo.updateProgress(jobId, line - 1);
                }
            }
            imported += flush(chunk);
        }
        return new ImportReport(line - 1, imported, invalid);
    }

    private int flush(Map<String, ProductRow> chunk) {
        if (chunk.isEmpty()) return 0;
        var rows = List.copyOf(chunk.values());
        tx.executeWithoutResult(status ->                       // ✓ mỗi chunk một transaction ngắn
            jdbc.batchUpdate(UPSERT, rows, rows.size(), (ps, r) -> {
                ps.setString(1, r.sku());
                ps.setString(2, r.name());
                ps.setBigDecimal(3, r.price());
                ps.setInt(4, r.stock());
            }));
        chunk.clear();
        return rows.size();
    }
}
```

`switch` với **record pattern** (`case RowResult.Ok(ProductRow row)`) là tính năng chính thức của Java 21. Do `RowResult` là `sealed` nên compiler kiểm tra được switch đã xử lý đủ mọi trường hợp.

> Chính sách ở đây là **bỏ qua dòng lỗi, import phần còn lại**, và mỗi chunk commit riêng. Nếu nghiệp vụ cần all-or-nothing thì dùng cách C (staging), hoặc chạy validate toàn bộ file trước (dry run), không có lỗi mới ghi.

### Kiểm chứng

| | Code cũ | Code mới |
|---|---|---|
| Lượt gọi DB | Khoảng 2 triệu | Khoảng 1.000 lần `batchUpdate`. Driver gộp thành INSERT nhiều VALUES nên số câu lệnh thực tế còn ít hơn |
| Thời gian | Khoảng 2 giờ, càng về sau càng chậm | Vài phút, tốc độ đều từ đầu đến cuối (tự đo trên máy của bạn) |
| Một dòng lỗi | Rollback toàn bộ | Ghi vào `errors.csv`, các dòng khác vẫn được import |
| Chạy lại sau sự cố | Dữ liệu trùng hoặc lưng chừng | Kết quả giống hệt (upsert) |

Kiểm tra batching có thật sự chạy không:

- **Nếu dùng JPA:** bật `spring.jpa.properties.hibernate.generate_statistics: true`. Cuối mỗi session, log in ra dòng `... nanoseconds spent executing N JDBC batches`. Nếu `N = 0` thì batch **không chạy**, kiểm tra lại IDENTITY.
- **Ở phía PostgreSQL:** xem `pg_stat_statements` để biết số lần gọi câu INSERT. Con số phải ở mức hàng nghìn, không phải hàng triệu.

Integration test với PostgreSQL thật (Testcontainers, bài 60). Không dùng H2, vì H2 không giống `ON CONFLICT` của PostgreSQL:

```java
@Test
void importBoQuaDongLoi_khuTrung_vaChayLaiKhongNhanDoi() throws IOException {
    String csv = """
        sku,name,price,stock
        SP-1,Áo thun,100.5,10
        SP-2,"Áo thun, cổ tròn",200,5
        SP-3,Quần jean,"12,5",3
        SP-1,Áo thun mới,120,8
        """;

    var report = service.run(jobId, toStream(csv), errorWriter);

    assertThat(report.imported()).isEqualTo(2);                     // SP-1 (dòng sau) + SP-2
    assertThat(report.invalid()).isEqualTo(1);                      // SP-3 sai giá
    assertThat(findBySku("SP-1").getPrice()).isEqualByComparingTo("120");
    assertThat(findBySku("SP-2").getName()).isEqualTo("Áo thun, cổ tròn");   // ✓ dấu phẩy trong ngoặc kép

    service.run(jobId, toStream(csv), errorWriter);                 // chạy lại
    assertThat(productCount()).isEqualTo(2);                        // ✓ idempotent
}
```

---

## Câu chuyện STAR mẫu

> Thay bằng số liệu và bối cảnh dự án của bạn.

- **Situation:** Import file sản phẩm hàng tuần (khoảng 1 triệu dòng) mất khoảng 2 tiếng. Chỉ cần một dòng sai là rollback toàn bộ, mỗi tháng có 2–3 lần team vận hành phải chạy lại cả buổi tối.
- **Task:** Em cần rút ngắn thời gian import, và cho phép import phần dữ liệu đúng kèm báo cáo dòng lỗi.
- **Action:** Em đo và thấy 2 triệu lượt gọi DB, cộng với việc IDENTITY làm Hibernate không batch được. Em viết lại phần import: đọc stream bằng Commons CSV, validate từng dòng và gom lỗi ra file CSV, ghi bằng `JdbcTemplate.batchUpdate` với `ON CONFLICT` theo chunk 1.000 dòng, bật `reWriteBatchedInserts`, chạy dạng job có tiến độ.
- **Result:** Thời gian import giảm từ khoảng 2 tiếng xuống còn vài phút. Không còn phải chạy lại cả file vì một dòng lỗi. Admin tự sửa lỗi theo file báo cáo, không cần nhờ dev.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Import 1 triệu dòng từ file vào database, bạn làm thế nào cho nhanh và an toàn?"*

> "Em tách thành 3 phần. Đọc: dùng CSV parser đọc dạng stream, không load cả file vào RAM và không `split` bằng dấu phẩy. Validate: kiểm tra từng dòng, gom tất cả lỗi kèm số dòng ra một file báo cáo, không để một dòng lỗi làm hỏng cả file.
>
> Ghi: gom theo chunk khoảng 1.000 dòng, mỗi chunk một transaction, dùng `JdbcTemplate.batchUpdate` với `INSERT ... ON CONFLICT DO UPDATE` để upsert, kèm `reWriteBatchedInserts` của driver PostgreSQL. Nhờ upsert nên chạy lại bao nhiêu lần cũng an toàn. Nếu dùng JPA thì phải tránh `IDENTITY` vì nó làm Hibernate tắt batching, chuyển sang `SEQUENCE` và flush/clear sau mỗi chunk. Dữ liệu cực lớn thì em dùng `COPY` vào bảng staging rồi gộp bằng SQL.
>
> Cả quá trình chạy dạng job bất đồng bộ có tiến độ. Dự án trước của em giảm thời gian import từ khoảng 2 tiếng xuống vài phút bằng cách này."

---

## 6. Câu hỏi đào sâu

**"Vì sao `IDENTITY` lại làm hỏng batch insert?"**

> Với `IDENTITY`, ID chỉ có sau khi DB thực hiện INSERT. Hibernate cần ID ngay khi `persist()` để đưa entity vào persistence context, nên nó phải chạy INSERT ngay lập tức, không thể giữ lại để gom batch. Với `SEQUENCE`, Hibernate lấy trước một dải ID (pooled optimizer theo `allocationSize`), gán ID ngay trong bộ nhớ, rồi gom các INSERT lại gửi một lần.

**"Nghiệp vụ yêu cầu file có lỗi thì không import gì cả. Bạn đổi thiết kế thế nào?"**

> Có 2 cách. Cách thứ nhất: chạy 2 lượt, lượt đầu chỉ validate (dry run) và trả về file lỗi, không lỗi thì mới chạy lượt ghi. Đơn giản nhưng phải đọc file 2 lần. Cách thứ hai: `COPY` vào bảng staging, validate bằng SQL, nếu không có lỗi thì gộp sang bảng thật trong **một câu lệnh, một transaction**. Không nên giữ một transaction mở suốt quá trình đọc 1 triệu dòng bằng Java.

**"Import đang chạy thì server restart. Xử lý thế nào?"**

> Vì ghi bằng upsert nên job idempotent: chạy lại từ đầu vẫn ra kết quả đúng, chỉ tốn thêm thời gian. Muốn chạy tiếp từ chỗ dừng thì lưu checkpoint (số dòng của chunk cuối cùng đã commit) vào `import_job`, khi chạy lại thì bỏ qua đến dòng đó. Spring Batch có sẵn cơ chế này qua `JobRepository`. Ngoài ra cần một job dọn dẹp để đánh dấu các import `RUNNING` quá lâu là thất bại, rồi cho chạy lại.

**"Import 1 lần để migrate 50 triệu dòng thì có cần làm gì thêm không?"**

> Với lần nạp lớn một lần, có thể tạm bỏ các index phụ và foreign key rồi tạo lại sau khi nạp xong, vì tạo index một lần nhanh hơn cập nhật index cho từng dòng. Dùng `COPY`, chia file theo khoảng ID để nạp song song, chạy `ANALYZE` sau khi nạp. Phải làm ngoài giờ cao điểm và có kế hoạch rollback (bài 48).

---

## 7. Ghi nhớ nhanh

- Chậm vì: **2 lượt gọi DB mỗi dòng**, `IDENTITY` **tắt JDBC batching**, persistence context phình to, một transaction khổng lồ.
- Đọc file bằng **CSV parser dạng stream** (Commons CSV), không dùng `getBytes()` và `split(",")`.
- Ghi theo **chunk khoảng 1.000 dòng, mỗi chunk một transaction**: `JdbcTemplate.batchUpdate` + `ON CONFLICT DO UPDATE` + `reWriteBatchedInserts=true`. **Khử trùng key trong chunk.**
- JPA thì: `SEQUENCE` + `hibernate.jdbc.batch_size` + `flush()`/`clear()` mỗi chunk. Kiểm chứng bằng `generate_statistics`.
- Validate từng dòng, gom lỗi ra file. Chốt với nghiệp vụ: **bỏ qua dòng lỗi** hay **all-or-nothing** (staging + `COPY`). Upsert để **chạy lại an toàn**.
