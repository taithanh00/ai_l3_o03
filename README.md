# O03: Tổng hợp và chấm lại

Tiếp nối [O02](https://github.com/taithanh00/ai_l3_o02/blob/main/README.md): báo cáo cuối được một model khác vai chấm lại theo rubric, sửa tối đa 2 vòng,
và không bao giờ giấu phần chưa đạt.

```
kết quả worker ──> viết nháp ──> chấm (code + model) ──đạt──> trả ra
                        ^               │ chưa đạt
                        └──── sửa ──────┘ tối đa 2 vòng, hết vòng: bản tốt nhất + CẢNH BÁO
```

## Cần nộp nằm ở đâu

| Phần | File |
|---|---|
| Tổng hợp, rubric, vòng chấm và sửa | [app/report.py](app/report.py) |
| Trước và sau khi sửa, lỗi model tự mắc | [evidence/1-natural-lan.md](evidence/1-natural-lan.md) |
| Trước và sau khi sửa, lỗi cài sẵn | [evidence/4-planted.md](evidence/4-planted.md) |
| Hết 2 vòng vẫn chưa đạt | [evidence/round-limit-reached.md](evidence/round-limit-reached.md) |

Mọi bản nháp và nhận xét cũng được lưu trong bảng `report_versions` của `data/reports.db`.

## Kết quả chạy thật

| Ca | Lỗi ở bản nháp | Sau vòng 1 | Sau vòng 2 | Token |
|---|---|---|---|---|
| 1. Model tự viết | 1 | 0 | - | 16733 |
| 2. Model tự viết, sự cố khác | 0 | - | - | 7704 |
| 3. Thiếu billing-worker, model tự viết | 0 | - | - | 8858 |
| 4. **Cài sẵn**: bịa DDoS, bịa 3200 khách, giấu worker lỗi | 4 | 1 | 0 | 17097 |

Chấm và sửa làm token tăng khoảng gấp đôi, nên chỉ đáng dùng khi độ đúng quan trọng hơn tốc độ.

## Rubric

| Tiêu chí | Code kiểm tra | Model kiểm tra |
|---|---|---|
| `nguon`: đúng nguồn | Mỗi dòng có nhãn, nhãn trỏ tới worker có kết quả thật | Ý có đúng là của worker đó |
| `khong_bia`: không bịa | Con số phải có trong kết quả của worker được ghi nhãn | Nguyên nhân, mức ảnh hưởng, khuyến nghị; suy đoán không bị viết thành khẳng định |
| `neu_phan_thieu`: nêu phần thiếu | Mỗi worker lỗi có một dòng `[worker lỗi: tên]` | |

Nếu model chấm không chạy được thì báo cáo **không** được coi là đạt, mà kèm cảnh báo.

## Điều rút ra

Ở bản đầu, nhãn cho phần thiếu là `[trạng thái]`. Model hiểu đó là chỗ cần điền nên viết `[thiếu]`, và sửa 2 vòng vẫn không đạt.
Trần vòng sửa chặn được việc lặp mãi. Cách sửa là đổi nhãn cho rõ nghĩa và để nhận xét nói đúng định dạng cần có.

**Giới hạn:** model chấm cũng có thể sai, và nó khá khắt khe: mọi khuyến nghị mà worker không nêu đều bị coi là bịa.

## Chạy

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python run_cases.py       # cần Claude Code
.venv\Scripts\python -m pytest -q
```
