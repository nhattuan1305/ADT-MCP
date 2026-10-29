# Tìm CDS thay cho table (on-premise → Cloud)

Code on-premise hay `SELECT` thẳng từ table chuẩn (MARA, VBAK, BKPF…). ABAP
Cloud không cho đọc các table đó; phải đọc CDS đã release **C1**. SAP ghi sẵn
CDS thay thế (*successor*) trong API release state của table, nên không phải
đoán.

## Bước 1: hỏi successor của mọi table trong code, một lần gọi (tối đa 50)

```
api_release_state("DEV-100", objects=["TABL MARA", "TABL VBAK", "TABL BKPF", "TABL MAKT"])
  MARA TABL NOT RELEASED (state: NOT_RELEASED,NOT_TO_BE_RELEASED)
    successors: I_PRODUCT, I_PRODUCTPROCUREMENT, I_PRODUCTQM, I_PRODUCTSALES, I_PRODUCTSTORAGE_2
  VBAK TABL NOT RELEASED (state: NOT_RELEASED,NOT_TO_BE_RELEASED)
    successors: I_SALESDOCUMENT
  BKPF TABL NOT RELEASED (state: NOT_RELEASED,NOT_TO_BE_RELEASED)
    successors: I_JOURNALENTRY
  MAKT TABL NOT RELEASED (state: NOT_RELEASED)
```

Kết quả đo trên một tenant S/4HANA Cloud:

| Table on-premise | CDS trên Cloud (successor) |
| --- | --- |
| MARA | I_PRODUCT, I_PRODUCTSALES, I_PRODUCTPROCUREMENT, I_PRODUCTQM, I_PRODUCTSTORAGE_2 |
| MARC | I_PRODUCTPLANTBASIC, I_PRODUCTPLANTSALES, I_PRODUCTPLANTPROCUREMENT, … |
| VBAK / VBAP | I_SALESDOCUMENT / I_SALESDOCUMENTITEM |
| LIKP | I_DELIVERYDOCUMENT |
| KNA1 / LFA1 | I_CUSTOMER / I_SUPPLIER |
| BKPF / BSEG | I_JOURNALENTRY / I_OPERATIONALACCTGDOCITEM |
| ACDOCA | I_JOURNALENTRYITEM, I_GLACCOUNTLINEITEM, I_GLACCOUNTLINEITEMRAWDATA |
| EKKO / EKPO | I_PURCHASEORDERAPI01 / I_PURCHASEORDERITEMAPI01 |
| T001 / T005 | I_COMPANYCODE / I_COUNTRY |
| MAKT, USR02 | (không có successor, xem bước 2) |

Một table có nhiều successor (MARA, MARC) là vì dữ liệu được tách theo
nghiệp vụ: chọn CDS chứa field cần dùng (dữ liệu bán hàng → I_PRODUCTSALES).

## Bước 2: table không có successor

Where-used của table trên Cloud không liệt kê CDS (MAKT: hơn 1000 chỗ dùng,
không có CDS nào). Tìm theo tên nghiệp vụ rồi xác nhận CDS đó đọc từ table:

```
search_objects("DEV-100", "I_PRODUCTDESC*", object_type="DDLS", released=True)
  → I_PRODUCTDESCRIPTION, I_PRODUCTDESCRIPTION_2, I_PRODUCTDESCRIPTIONTP_2
cds_dependencies("DEV-100", "I_PRODUCTDESCRIPTION", tree=True)
  I_ProductDescription (CDS_VIEW) [DCL]
    FROM MAKT (TABLE)
    LEFT_OUTER_JOIN I_Language (CDS_VIEW)
      FROM T002 (TABLE)
```

## Bước 3: chốt CDS dùng được

`api_release_state(objects=[…DDLS…])` phải ra `RELEASED C1`. Filter
`released=True` của `search_objects` gồm cả C0 (chỉ extend) và contract chỉ
cho key user, nên không đủ để kết luận.

## Bước 4: map field

Tên field CDS khác tên field table. Đọc source CDS
(`get_source(…, to_file=…)` vì CDS chuẩn thường dài) và tìm
`<table>.<field> as`:

```
mara.matnr  → Product            (I_PRODUCT)
mara.mtart  → ProductType        (I_PRODUCT)
makt.maktx  → ProductDescription (I_PRODUCTDESCRIPTION)
```

Successor có thể đọc qua một CDS khác chứ không thẳng từ table (ví dụ
I_SALESDOCUMENT không có dòng `vbak.vbeln as`): dùng
`cds_dependencies(tree=True)` để lần xuống tới table, rồi map theo CDS ở giữa.
`[DCL]` trong cây nghĩa là CDS có access control, kết quả đọc được phụ thuộc
quyền của user.

Không có phiên SAP: MCP `sap-docs` (`sap_get_object_details`) đọc cùng dữ liệu
successor từ Cloudification Repository của SAP.
