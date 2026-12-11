# 🎬 HƯỚNG DẪN BẮT BUỘC CHO AI AGENT (AUTO-LOADED WORKSPACE RULES)

Khi người dùng yêu cầu xử lý / làm video review cho một tập phim mới trong thư mục này (ví dụ: *"xử lý tập mới giúp tôi"*, *"chạy review tập X nhé"*), bạn **BẮT BUỘC** phải tuân thủ tuyệt đối quy trình kỹ thuật, cấu trúc **30s Mở Màn Thoại Gốc Cao Trào (Cold Open Dubbing)** và văn phong **Người Kể Chuyện (Storyteller)** dưới đây (xem chi tiết đầy đủ hơn trong `README.md`).

---

## 1. QUY TRÌNH THỰC THI TỰ ĐỘNG (END-TO-END WORKFLOW)

### Bước 1: Kiểm tra đầu vào & tùy chọn che sub
- File nguồn nằm trong `input/*.mp4` và `input/*.srt` (tất cả các script trong `pipeline/` đã tự động nhận diện file trong `input/` trên cả macOS lẫn Windows).
- Kiểm tra yêu cầu của người dùng:
  - Nếu người dùng nói **"không cần che mờ sub"** (hoặc mặc định không yêu cầu), đặt `BLUR_SUBS = False` trong `pipeline/assemble.py`.
  - Nếu người dùng **cần che mờ sub Trung**, đặt `BLUR_SUBS = True` trong `pipeline/assemble.py` (thuật toán `detect_all_seg_boxes` sẽ tự động dò hộp chữ 2D ôm sát từng câu thoại kết hợp nội suy tọa độ dọc `interp_y` từ file `.srt`).
- Luôn giữ mặc định trong `pipeline/assemble.py`:
  - `ORIG_VOL = 0.0` (tắt hoàn toàn tiếng video gốc ở cả `INTRO_DUB` lẫn phần Review để không bị nháy âm thanh nền đầu câu thoại, giữ 100% giọng lồng tiếng Việt sạch).
  - `BURN_SUBS = False` (không chèn phụ đề tiếng Việt hay tiêu đề góc trên vào video; xuất phụ đề rời ra `output/review_vi.srt`).
  - `REQUIRE_ANCHOR_CHECK = True` (cổng khóa an toàn: tự động chặn `make_srt` và `plan` nếu kịch bản bị chia đều cửa sổ máy móc, thiếu dẫn chứng mốc SRT `# @ev`, hoặc có nguy cơ lệch cảnh).

### Bước 2: Chạy tiền xử lý (Chạy song song để tối ưu tốc độ)
1. Chạy rút gọn SRT và dò vùng sub cứng (hỗ trợ cả `zsh/bash` trên macOS và `PowerShell` trên Windows):
   ```bash
   # macOS (zsh/bash): export PYTHONIOENCODING=utf-8
   # Windows (PowerShell): $env:PYTHONIOENCODING="utf-8"
   python pipeline/condense_srt.py
   python pipeline/detect_subband.py
   ```
2. Chạy song song 3 tác vụ:
   - `python -u pipeline/asr.py` (chỉ quét Whisper `large-v3` trên các khoảng trống SRT > 40 giây).
   - `python -u pipeline/shots.py` (tách cảnh đa luồng 8 nhân `ProcessPoolExecutor`).
   - `python -u pipeline/contact_sheets.py` (xuất ~22 bảng ảnh tổng quan vào `work/sheets/`).
3. Sau khi `shots.py` hoàn tất, chạy `python -u pipeline/overlay_text.py` để lọc bỏ các cảnh dính thẻ tên nhân vật / chữ nổi ngoài vùng sub.

### Bước 3: Đọc toàn bộ cốt truyện & Viết kịch bản `pipeline/script_beats.py` (Gồm `INTRO_DUB` 30s + `BEATS` Review)
- Đọc toàn bộ `work/srt_condensed.txt`, `work/asr_gaps.txt` và xem các tấm ảnh trong `work/sheets/*.jpg` để nắm rõ nhân vật, diễn biến và cao trào.
- Lập **Bảng tên nhân vật Hán Việt chuẩn** và giữ thống nhất từ đầu đến cuối.
- Kịch bản trong `pipeline/script_beats.py` bắt buộc gồm **2 phần nối tiếp nhau**:
  1. **`INTRO_DUB` (~30 giây Mở màn Lồng tiếng Thoại gốc Cay nghiệt / Gay cấn – TUYỆT ĐỐI KHÔNG SPOIL KẾT QUẢ):**
     - **QUY TẮC CHỌN CẢNH (CẤM SPOIL KẾT CỤC):** Chọn phân cảnh **cay nghiệt, ức chế tột độ** (bị sỉ nhục, bị phản bội phũ phàng, bị vu oan giá họa, bị chà đạp kỷ vật...) hoặc phân cảnh **gay cấn đang bỏ lửng trước khi lật kèo**. **TUYỆT ĐỐI KHÔNG** lấy cảnh kết quả cuối phim (như cảnh phản diện đã bị trừng phạt phá sản hay cảnh lộ diện thân phận giải quyết xong xuôi) đưa lên 30s đầu vì sẽ làm mất sự tò mò của khán giả.
     - Gọt bỏ các đoạn thoại phụ rườm rà ở giữa để cô đọng các câu va chạm cay nghiệt/gay cấn nhất trong khoảng **28 – 35 giây** (`3 – 6` cụm cảnh gốc liền mạch `block_id`).
     - **QUY TẮC TÁCH VOICE NGẮT NGHỈ TỰ NHIÊN (BẮT BUỘC):** Tuyệt đối **KHÔNG gộp nhiều câu thoại thành 1 đoạn dài ngoằng** bắt TTS đọc liền một hơi. Chỗ nào trong `.srt` gốc nhân vật ngắt câu, lấy hơi hoặc chuyển ý thì **bắt buộc tách thành 1 phần tử riêng trong `INTRO_DUB`** (mỗi câu/vế ngắn chỉ **4 – 15 âm tiết**, dài **0.8 – 3.0 giây**, tổng cộng **12 – 16 câu thoại ngắn** cho 30 giây mở màn) để TTS đọc thành **một file voice mới riêng biệt**, kèm khoảng nghỉ `post_pause_sec` (`0.20s – 0.60s`) khớp với khẩu hình và nhịp chuyển góc máy trên màn hình.
     - Định dạng mỗi dòng trong `INTRO_DUB` (**BẮT BUỘC** kèm dẫn chứng `# @ev` khớp phụ đề/cảnh gốc):
       `(block_id, "h:mm:ss.s", sfx_lead_sec, post_pause_sec, "Câu thoại ngắn"),  # @ev h:mm:ss <trích thoại gốc Trung hoặc [visual] mô tả cảnh>`.
     - **Khóa nhịp khớp khẩu hình cho `block_id`:** Mỗi `block_id` chỉ gom tối đa **1 – 2 câu liền nhau của cùng 1 cảnh/1 người nói** (tránh gom 4–5 câu vào 1 block gây trôi nhịp); cứ đổi người nói hoặc chuyển góc máy/cảnh mới thì đặt `block_id` mới bám đúng mốc giây thật trong SRT (`verify_anchors.py srt` / `grep`).
     - Ngay sau câu thoại cuối cùng của `INTRO_DUB` (điểm cắt Cliffhanger), `assemble.py` sẽ tự động chèn **0.55 giây khựng hình chuyển cảnh (Freeze Frame + Fade tối dần)** trước khi vào `BEATS`.
  2. **`BEATS` (Phần Review Người Kể Chuyện – Tự động co giãn số beat theo thời lượng phim gốc `input/*.mp4`):**
     - **Bảng co giãn số beat theo thời lượng phim gốc (khóa trần an toàn `≤ 160` beat để không quá tải context, giữ 100% độ chính xác khớp cảnh):**
       - Phim gốc **ngắn `< 1h30`** (`< 90p`): **`95 – 110` beat** (`~5.800 – 6.800` âm tiết → `~19 – 22 phút` VI / `~21 – 24 phút` ES ở `1.10x`).
       - Phim gốc **trung bình `1h30 – 2h10`** (`90 – 130p`): **`115 – 128` beat** (`~7.000 – 7.900` âm tiết → `~22 – 26 phút` VI / `~25 – 28 phút` ES ở `1.10x`).
       - Phim gốc **dài `2h10 – 2h40`** (`130 – 160p`): **`135 – 148` beat** (`~8.200 – 9.100` âm tiết → `~26 – 29 phút` VI / `~29 – 33 phút` ES ở `1.10x`).
       - Phim gốc **siêu dài `> 2h40`** (`> 160p`): **`150 – 160` beat** (`~9.100 – 9.800` âm tiết → `~29 – 32 phút` VI / `~33 – 36 phút` ES ở `1.10x`).
     - **Beat 1 – Beat 2 (Cầu nối Mở Vòng Lặp Tò Mò – Không Spoil Kết Cục):** Nối tiếp ngay sau điểm cắt 30s mở màn (bằng ngôi thứ ba Người Kể Chuyện) để xoáy sâu vào sự cay nghiệt/bất công vừa diễn ra và hé mở ẩn ý rằng kẻ phản diện thực dụng kia vừa tự tay đẩy mình vào bi kịch hoặc mở ra bước ngoặt đổi đời mà không hề hay biết (giữ kín kết cục cuối phim để dẫn dắt người xem theo dõi từ đầu).
     - **Beat 3 trở đi:** Kể tuyến tính toàn bộ câu chuyện theo phong cách Người Kể Chuyện ngôi thứ ba (với phim dài `≥ 2h10`, đào sâu hơn các đoạn tình cảm, tâm lý, đấu trí và cao trào vả mặt thay vì lướt nhanh).
     - **BẮT BUỘC NEO BẰNG CHỨNG SRT CHO TỪNG BEAT (`# @ev`):** Mỗi dòng trong `BEATS` **bắt buộc** gắn comment dẫn chứng ngay cuối dòng:
       `("h:mm:ss-h:mm:ss", "Lời bình ngôi thứ ba..."),  # @ev h:mm:ss <trích >=2 chữ Hán thật trong SRT/ASR tại mốc đó>`
       *(Với cảnh câm thuần hành động không có thoại trong SRT/ASR, ghi `# @ev h:mm:ss [visual] <mô tả cảnh trên sheet_XXXX.jpg>`; tỷ lệ `[visual]` tối đa 30%)*.
- **CỔNG KIỂM TRA BẮT BUỘC TRƯỚC KHI LỒNG TIẾNG (`verify_anchors.py check`):**
  Chạy lệnh kiểm tra tự động toàn diện (kiểm tra **0 ký tự cấm**, độ dài vế câu, **chống chia đều cửa sổ máy móc**, xác thực **trích thoại `# @ev` thực sự tồn tại trong `input/*.srt` / `work/asr.json` đúng tại mốc đó**, đối chiếu Hán-Việt toàn phim chống trôi cảnh, và kiểm tra đủ cảnh sạch không slow-motion):
  ```bash
  python pipeline/verify_anchors.py check
  ```
  - **BẮT BUỘC đạt `0 errors`** trước khi chạy Bước 4 (`assemble.py make_srt` và `assemble.py plan` cũng tự động chạy lại cổng kiểm tra này và từ chối chạy nếu còn bất kỳ lỗi nào).
  - Nếu cần dò nhanh mốc cảnh thật của beat `N`, dùng các lệnh hỗ trợ tích hợp sẵn:
    - `python pipeline/verify_anchors.py suggest N` (tìm vị trí SRT khớp tên riêng/thuật ngữ Hán-Việt của beat `N`)
    - `python pipeline/verify_anchors.py grep <từ_khóa_Trung>` / `python pipeline/verify_anchors.py srt START END` / `python pipeline/verify_anchors.py sheet TIME`

### Bước 4: Lồng tiếng Tách Vế Câu bằng Model Local `VieNeu-TTS-v3-Turbo` (Giọng chuẩn `Ngọc Huyền`, Lossless WAV 48kHz, `split_clauses=True`)
1. Xóa sạch cache âm thanh cũ (`work/tts/narration/*.wav`, `work/tts/narration/*.mp3` và `work/aud/*.wav`).
2. Xuất toàn bộ các câu ngắn của `INTRO_DUB` (`1 .. M`) nối tiếp với **các vế câu đã tách theo dấu phẩy `,`** của `BEATS` (`M+1 .. M+K`, trung bình ~12–18 chữ/vế, giữ nguyên dấu `,` hoặc `.` ở cuối vế) ra file `work/tts/narration.srt` kèm bảng ánh xạ `work/tts/beat_clause_map.json` (**tuyệt đối không gộp cả beat dài 60 chữ thành 1 dòng SRT gửi TTS**, và **tuyệt đối không nạp file `.txt`**):
   ```bash
   python pipeline/assemble.py make_srt
   ```
3. **Chạy lồng tiếng bằng Model Local `VieNeu-TTS-v3-Turbo` (`D:\final_I2V\TTS_venu`) qua `tools/run_vieneu_tts.py` (Khuyên dùng – 100% Offline, WAV Lossless 48kHz `PCM_16`, Không giới hạn API):**
   ```powershell
   & "D:\final_I2V\TTS_venu\.venv\Scripts\python.exe" "d:\final_I2V\review_tool\tools\run_vieneu_tts.py" --workers 4 --threads 6
   ```
   - Sử dụng trực tiếp model local **`VieNeu-TTS-v3-Turbo`** tại `D:\final_I2V\TTS_venu` (ONNX `fp32`) với giọng preset chuẩn **`Ngọc Huyền`** (48kHz, tự động chạy đa luồng 4 tiến trình ONNX offline, không phụ thuộc mạng hay bị lỗi `Retry: 25` / rate limit).
   - Tự động xóa sạch file cũ trong `work/tts/narration/`, đọc `work/tts/narration.srt` (~450–720 dòng vế câu ngắn tùy số beat) và xuất thẳng **WAV lossless 48 kHz `PCM_16`** (`1.wav … (M+K).wav`) trong ~4–7 phút (**CẤM nén trung gian MP3 bitrate thấp** gây rè kim loại). Sau khi xong, chạy kiểm tra `ffprobe` toàn bộ WAV để đảm bảo `0` cue cụt tiếng hoặc lặp chữ (`long_stutter`).
   - *(Tùy chọn dự phòng)* Nếu muốn chạy qua tool `DgtAutoTTSMM` (MCP `dgt-auto-tts`, giọng `viet_rv_v3_dt6fwnxQ`, `speed=1.0`, `speech-02-hd`) thì mới dùng `python -u tools/run_dgt_tts.py`.

### Bước 5: Dựng video, Kiểm tra Sát Cảnh & QA, Xuất Bộ SEO
1. Chạy `python -u pipeline/assemble.py audio plan audit`:
   - `plan` tự động kiểm tra lại toàn bộ mốc neo cảnh (`verify_anchors.py`), xuất `work/intro_meta.json` (`intro_dur`) và `work/plan.json`, đảm bảo **`beats with slow-motion fill: []`** (nếu có beat bị làm chậm, nới nhẹ cửa sổ quanh đúng cảnh đó rồi chạy lại `plan`).
   - `audit` tự động đối chiếu từng đoạn hình thực tế đã chọn trong `work/plan.json` với lời thoại SRT gốc và xuất báo cáo `work/audit_report.txt`. Kiểm tra các beat gắn nhãn `[CHECK]` / `[VISUAL]` (`python pipeline/verify_anchors.py audit --flagged`) và đối chiếu với `work/sheets/sheet_*.jpg` để chắc chắn **100% beat khớp đúng cảnh trước khi render**.
2. Chạy `python -u pipeline/assemble.py beats final` để xuất `output/review_vi.mp4` (gồm 30s Intro Thoại + 0.55s Chuyển cảnh + Review, tự động áp dụng tốc độ xuất chuẩn **`EXPORT_SPEED = 1.10`** tức `1.1x` cho cả hình lẫn tiếng bằng **`rubberband=tempo=1.10:pitch=1.0:formant=preserved`** kết hợp `highpass=f=60` + khuếch đại tuyến tính về `-15.5 LUFS` + `alimiter=-1.5dB` — **KHÔNG dùng `atempo` WSOLA hay `acompressor` gắt** để giữ giọng trong, ấm, tuyệt đối không rè), `output/review_vi.srt` (đã đồng bộ mốc thời gian theo `1.1x`), `output/kich_ban_review.txt`.
3. Chạy kiểm tra chất lượng hậu kỳ:
   - `python -u pipeline/qa_tts.py` (chạy kiểm tra phát âm tên riêng và câu chữ trải đều từ đầu, giữa tới cuối tập theo tổng số beat thực tế `1 .. N`).
   - `python -u pipeline/qa_sheet.py` -> mở xem toàn bộ các ảnh `work/qa/qa_*.jpg` (chụp đúng điểm giữa `(start_sec + end_sec) / 2` của từng beat trên video `1.1x`). Nếu bất kỳ beat nào dính thẻ *"未完待续 / 完结"*, thẻ tên tập, màn hình đen, hoặc lệch cảnh/nhân vật, sửa lại cửa sổ + `# @ev` của beat đó rồi chạy lại `python -u pipeline/assemble.py plan audit beats final` (nhờ cache `.sig`, chỉ những beat sửa mới phải render lại, mất ~15 giây).
4. *(Tùy chọn)* Nếu cần xuất bộ 3 ảnh Thumbnail, chạy `python -u pipeline/make_thumbnails.py` ngay ở bước này (trước khi xóa `work/` và `input/`).
5. Tạo file `output/youtube_seo.txt` (gồm Top 5 Tiêu đề tối ưu CTR, Mô tả kèm ~10 mốc thời gian Chapters lấy trực tiếp từ trường `start_sec` trong `work/plan.json` — đã bao gồm `intro_dur` và hệ số `1.10x`, Thẻ Tags và Bình luận ghim) và gửi trực tiếp trong khung chat cho người dùng.

### Bước 6: Tự động dọn rác sau khi hoàn thành
- Sau khi đã kiểm tra xong thành phẩm trong `output/`, **BẮT BUỘC xóa sạch**:
  - Thư mục trung gian `work/`
  - Thư mục `pipeline/__pycache__/`
  - Các file `.mp4` và `.srt` trong `input/` (giữ lại `input/.gitkeep`).
- Chỉ để lại thư mục `output/` chứa thành phẩm cùng bộ code Core.

---

## 2. QUY TẮC MỞ MÀN 30S THOẠI GỐC (`INTRO_DUB`) & VĂN PHONG "NGƯỜI KỂ CHUYỆN" (`BEATS`)

### 2.1. Quy tắc Vàng cho 30 giây Mở màn Lồng tiếng Thoại gốc (`INTRO_DUB` – Cay Nghiệt / Kịch Tính nhưng Không Spoil Kết Quả)
- **Đồng nhất 1 giọng đọc duy nhất:** Sử dụng chính giọng đọc của kênh cho cả phần 30s thoại mở màn và phần Review để giữ sự đồng nhất xuyên suốt video.
- **Chọn Đỉnh Điểm Cay Nghiệt / Bỏ Lửng Trước Khi Lật Kèo (Cấm Spoil Kết Quả):**
  - Chỉ chọn những phân cảnh **cay nghiệt, ức chế nhất** (kẻ bội bạc chà đạp chân tình, tiểu tam ngông cuồng sỉ nhục, đám đông hùa nhau khinh miệt kỷ vật vô giá, tay sai bức tử nơi lãnh cung...) hoặc cảnh đối đầu đang ở thế ngàn cân treo sợi tóc **trước khi nhân vật chính tung đòn kết liễu**.
  - **CẤM** lấy cảnh kết quả cuối phim (khi kẻ ác đã quỳ gối phá sản, mọi chuyện đã ngã ngũ) làm 30s mở màn vì sẽ làm lộ hết kết cục.
- **Cắt Nhịp Nén & Khớp Cảnh Gốc 100%:**
  - Lấy trực tiếp các đoạn hình gốc (`block_id`, ưu tiên **1 – 2 câu liền nhau / block** và mở `block_id` mới mỗi khi đổi người nói hoặc chuyển góc máy) nơi nhân vật đang nói và gọt bỏ các đoạn thoại phụ rườm rà ở giữa để gói gọn trong **28 – 35 giây**.
  - `sfx_lead_sec` chỉ dùng để tạo khoảng lặng đầu cảnh (khi `ORIG_VOL = 0.0`, `assemble.py` luôn giữ khoảng lặng tuyệt đối — tuyệt đối không để nháy âm thanh nền gốc trước câu thoại).
- **Tách từng câu ngắt nghỉ thành Voice mới (Cấm chạy 1 câu dài ngoằng):**
  - Trong `INTRO_DUB`, tuyệt đối không ghép 3–4 câu thoại thành một câu dài 30–40 chữ.
  - Cứ mỗi chỗ ngắt nghỉ trong `.srt` gốc (mỗi vế/câu ngắn **4 – 15 âm tiết**, dài **0.8 – 3.0 giây**, tổng cộng **12 – 16 câu thoại ngắn**), phải tách thành **1 dòng độc lập** để TTS tạo **1 file voice mới riêng biệt**, sau đó nghỉ `post_pause_sec` (`0.20s – 0.60s` tùy theo nhịp nhân vật ngừng lấy hơi hoặc nhịp chuyển góc máy) rồi mới phát file voice tiếp theo. Cách này giúp giọng đọc có nhịp ngắt tự nhiên như người thật đang thoại và khớp khẩu hình từng giây.
- **Hiệu ứng Chuyển cảnh 0.55s & Cầu nối sang Review:**
  - Kết thúc 30s mở màn ngay ở câu thoại phán quyết / thời khắc sinh tử căng thẳng nhất (Cliffhanger), tự động khựng hình `0.55s` (Freeze Frame + Fade tối dần) rồi chuyển sang giọng **Người Kể Chuyện (ngôi thứ ba)** ở `BEATS[0]` và `BEATS[1]` để dẫn dắt mượt mà về đầu phim.

### 2.2. Phần thân Review (`BEATS`): Tuyệt đối giữ ngôi thứ ba (Người Dẫn Chuyện)
- Từ `BEATS[0]` trở đi (sau 30s mở màn), chuyển hoàn toàn sang **ngôi thứ ba của Người Dẫn Chuyện**:
  - **CẤM:** Dùng dấu hai chấm (`:`), ngoặc kép (`"`), hoặc nhảy sang ngôi thứ nhất/ngôi thứ hai nhập vai đối thoại trực tiếp (*tôi, tao, mày, cậu, tớ, chúng ta*, hoặc xưng *em, con, mình* như lời thoại trực tiếp của nhân vật).
  - **ĐƯỢC PHÉP (CHUẨN NGÔI THỨ BA):** Chuyển hóa toàn bộ lời thoại thành **lời kể gián tiếp lột tả tâm lý, động cơ, sự mỉa mai và đòn phản kích**; sử dụng tự nhiên các đại từ ngôi thứ ba chỉ nhân vật (*anh, cô, hắn, ả, ông, bà, cậu bé...*) và các từ ghép tiếng Việt thông dụng (*giật mình, mình mẩy, đàn em, con người, con đường, bà con...*).

### 2.3. Giải phẫu 3 lớp cho mỗi Beat Review & Nhịp Ngắt Tự Nhiên (50–65 âm tiết/beat)
- Mỗi beat trong `BEATS` chia thành **4–5 vế ngắn gọn có nhịp thở tự nhiên** ngăn cách bởi **3–4 dấu phẩy `,`** (mỗi vế dài **10–16 âm tiết**), và khi xuất phụ đề `.srt` cũng tự động tách theo từng vế ngắn để không hiện 1 đoạn chữ dài ngoằng trên màn hình:
  1. **Lớp 1 – Trạng thái / Bối cảnh mở nhịp (8–14 âm tiết đầu + dấu phẩy `,`):** Đặt ngay tâm lý hoặc sự đối lập (*"Giữa tiếng xì xào bàn tán đầy phẫn nộ của quan khách,"*).
  2. **Lớp 2 – Hành động cốt lõi dùng động từ mạnh (25–35 âm tiết giữa, chia 2–3 vế bằng dấu phẩy `,`):** Thay các từ nhạt nhẽo (*nói, làm, đi*) bằng động từ giàu sức nặng (*vạch trần, dội một gáo nước lạnh, phủi sạch quan hệ, tống đạt, rút sạch vốn, lột trần bộ mặt thật, đập tan ảo tưởng*).
  3. **Lớp 3 – Điểm nhấn cảm xúc / Châm biếm cuối câu (12–16 âm tiết cuối sau dấu phẩy `,`):** Khép lại beat bằng một dư âm đắt giá (*"...đẩy kẻ ăn cháo đá bát từ đỉnh cao danh vọng xuống thẳng vực sâu vạn trượng."*).

### 2.4. Kỹ thuật Nén Hội Thoại & Đòn Đối Lập Kép
- Phim ngắn Trung Quốc thường có các màn cãi vã kéo dài 15–20 phút. Tuyệt đối không dịch lặp lại từng câu cãi nhau mà **gom thành các nấc thang xung đột** (Khiêu khích -> Vạch mặt bằng chứng -> Phản đòn pháp lý -> Sụp đổ).
- Thường xuyên đặt hai hình ảnh trái ngược vào chung một câu văn (*trong khi nữ chính đứng trên bục nhận giải thưởng trăm tỷ dưới ánh đèn rực rỡ, thì gã chồng cũ lại đang khoác tạp dề bê từng thùng nước trong cửa hàng tiện lợi*).

### 2.5. Quy tắc Âm học & Cân Bằng Nhịp Ngắt Tự Nhiên / Khóa Tốc Độ TTS
- Mọi con số phải viết bằng chữ tiếng Việt chuẩn (*ba năm*, *tám mươi triệu tệ*, *bốn mươi phần trăm*, *hai mươi tệ một giờ*).
- Đan cài các cụm từ 4 chữ giàu nhạc tính (*ăn cháo đá bát, được đằng chân lân đằng đầu, kim chi ngọc diệp, trở mặt nhanh hơn lật sách, trốn chui trốn lủi, đầu đường xó chợ, tiền mất tật mang*).
- **Xử lý âm thanh trong `pipeline/assemble.py` (`stage_audio` & `stage_final`) – LOSSLESS WAV + `rubberband` SẠCH TUYỆT ĐỐI KHÔNG RÈ:** mỗi beat được tách theo dấu phẩy `,` thành các vế ngắn (`~12–16` chữ) trong `narration.srt` để TTS đọc từng hơi rõ chữ, giàu biểu cảm mà không bị hụt hơi hay nuốt chữ như khi đọc câu dài 60 từ, đồng thời trong `output/review_vi.srt` mỗi vế câu giữ nguyên ánh xạ 1–1 thành đúng 1 block phụ đề (không bị cắt ngang chữ bởi `split_chunks`). Model local `VieNeu-TTS-v3-Turbo` (`tools/run_vieneu_tts.py`, giọng `Ngọc Huyền` 48kHz) xuất thẳng **WAV lossless 48 kHz `PCM_16`** (`{idx}.wav`, **CẤM** nén MP3 bitrate thấp). Khi vào `stage_audio`, `assemble.py` tự ưu tiên đọc `.wav` (hoặc `.mp3` cho Edge-TTS `--lang es`), chỉ cắt khoảng lặng thừa ở đầu/cuối bằng `silenceremove` (`-46 dB`, giữ `0.02s` đầu / `0.04s` cuối), sau đó nối các vế trong cùng 1 beat với nhịp lấy hơi dấu phẩy tự nhiên `0.08s` (`clause_pause_samples`) tạo thành `work/aud/{i+1:03d}.wav`, và giữa các beat cách nhau `PAUSE = 0.14s`. **CẤM** đổi tốc độ từng beat, **CẤM** cắt/ghép/nén bên trong vế câu. Khi xuất thành phẩm cuối cùng (`stage_final`), toàn bộ video, phụ đề và âm thanh được tăng tốc đồng bộ ở mức **`EXPORT_SPEED = 1.10` (`1.1x`)** bằng bộ lọc chuẩn phòng thu **`rubberband=tempo=1.1000:pitch=1.0:formant=preserved`** + `highpass=f=60` + chuẩn hóa tuyến tính không nén động lực về `-15.5 LUFS` + `alimiter=limit=-1.5dB:attack=5:release=50` + AAC `192k` 48 kHz (**CẤM** dùng `atempo` WSOLA hay `acompressor` gắt gây rè kim loại).

### 2.6. Quy tắc Chọn Cửa Sổ Thời Gian (`spec`) Bám Sát Cảnh 100%, Chống Trôi & Không Làm Chậm (`slow: []`)
- **Độ rộng cửa sổ chặt & Chống chia đều máy móc (Khóa cứng bằng `verify_anchors.py`):**
  - **CẤM TUYỆT ĐỐI** chia đều thời lượng phim cho số beat (lỗi từng khiến Tập 25 lệch tới 10 phút). Cổng `verify_anchors.py` sẽ tự động **chặn đứng** (`exit 1`) nếu độ lệch chuẩn bước nhảy `step_stdev < 5.0s`, số độ rộng khác biệt `< 6`, hoặc ≥ 65% beat có cùng độ rộng.
  - Trung vị độ rộng cửa sổ mỗi beat trong `BEATS` giữ ở mức **35 – 50 giây** (dao động **25 – 65 giây**, **TUYỆT ĐỐI KHÔNG vượt quá 85–90 giây**, trung vị toàn tập không quá `65s`).
  - Từ Beat 3 trở đi, hai beat liên tiếp **không được chồng lấn (`overlap`) quá 10 giây** (khóa cứng lỗi ở `> 20s`).
- **Neo mốc thời gian có bằng chứng SRT thực tế (`# @ev`) + Đảm bảo đa cửa sổ con (`choose_for_windows`):**
  - Mọi dòng `INTRO_DUB` và `BEATS` bắt buộc gắn `# @ev h:mm:ss <trích chữ Hán thật từ SRT/ASR>` (hoặc `[visual] mô tả cảnh` cho cảnh câm). `verify_anchors.py` sẽ tự đối chiếu trực tiếp chữ Hán trích dẫn đó với `input/*.srt` + `work/asr.json` đúng quanh mốc `h:mm:ss` — **cấm bịa hoặc ước lượng mốc thời gian**.
  - Mỗi beat kể hành động nào (ví dụ: *tát lật mặt*, *ném xấp ảnh*, *đập vỡ lọ thuốc*, *cán bộ văn vật ập vào*) thì cửa sổ `h:mm:ss-h:mm:ss` phải đóng khung **đúng khoảnh khắc hành động đó diễn ra trên màn hình**.
  - Nếu 1 beat ghép **2 hành động ở hai thời điểm khác nhau** hoặc có cảnh hồi tưởng xen giữa, **bắt buộc tách thành 2 cửa sổ con cách nhau bằng dấu phẩy** (ví dụ `"0:38:20-0:38:38,0:38:52-0:39:18"`). Hàm `choose_for_windows()` trong `assemble.py` sẽ tự động chia thời lượng theo đúng thứ tự thời gian, **đảm bảo lấy hình từ ĐẦY ĐỦ cả 2 cửa sổ con** (không bao giờ bỏ sót cảnh hành động ngắn ở cửa sổ đầu).

---

## 3. CHẾ ĐỘ SONG SONG VIỆT – TÂY BAN NHA (`--lang vi` & `--lang es`)

Khi người dùng yêu cầu sản xuất song song cả bản **Tiếng Việt (`vi`)** và **Tiếng Tây Ban Nha (`es`)** (hoặc chạy riêng bản Tây Ban Nha) cho cùng 1 tập phim trong `input/`:

### 3.1. Dùng chung Tiền xử lý & Mốc cảnh `# @ev`, Tách Cache độc lập
- **Chỉ chạy Bước 2 (tiền xử lý) 1 lần duy nhất** trên `input/*.mp4` + `input/*.srt` → dùng chung `work/shots.json`, `work/shot_flags.json`, `work/video_meta.json`, `work/srt_condensed.json`, `work/asr.json`, `work/sheets/`.
- **Cache tách biệt hoàn toàn để chạy song song không xung đột:**
  - Bản Việt (`--lang vi`, mặc định): đọc `pipeline/script_beats.py`, lưu cache tại `work/`, xuất `output/review_vi.mp4`, `output/review_vi.srt`, `output/kich_ban_review.txt`, `output/youtube_seo.txt`.
  - Bản Tây Ban Nha (`--lang es`): đọc `pipeline/script_beats_es.py`, lưu cache riêng tại `work/es/`, xuất `output/review_es.mp4`, `output/review_es.srt`, `output/kich_ban_review_es.txt`, `output/youtube_seo_es.txt`.

### 3.2. Chuẩn Kịch bản Tây Ban Nha (`pipeline/script_beats_es.py`)
- **Dùng chung sườn cảnh đã chốt của bản Việt:** Giữ nguyên cấu trúc `INTRO_DUB` (~30s thoại gốc cay nghiệt không spoil kết cục, cùng `block_id` & `src_ts`), cùng số beat `BEATS` (`95–160` beat co giãn khớp 1–1 theo bảng thời lượng phim gốc của bản Việt), cùng cửa sổ thời gian sát cảnh và **giữ nguyên 100% comment `# @ev h:mm:ss <trích chữ Hán thật>`** để qua cổng `verify_anchors.py --lang es check`.
- **Văn phong Tây Ban Nha Mỹ Latinh (Español Latino neutro, tự nhiên, cuốn hút):**
  - `INTRO_DUB`: Ngôi thứ nhất/thứ hai đối thoại trực tiếp sắc bén (có thể dùng dấu `¿...?`, `¡...!`), tách câu ngắn `4–12` từ/dòng.
  - `BEATS`: Giữ **100% ngôi thứ ba (Narrador en tercera persona)** kể chuyện gián tiếp đầy kịch tính; **CẤM** dấu `:`, `;`, `"`, `'`, `()`, dấu gạch ngang thoại `—`/`–`, chữ số `0-9` (viết số bằng chữ tiếng Tây Ban Nha chuẩn: *tres años, ochenta millones, cinco minutos*), chữ Hán.
  - Mỗi beat tiếng Tây Ban Nha dài **35 – 52 từ** (~12–17 giây đọc thực tế ở `1.0x`), chia thành **3–4 vế ngắn** (`8–16` từ/vế) ngăn cách bằng dấu phẩy `,` để TTS đọc mượt và phụ đề `.srt` gọn gàng.
- **Tên nhân vật (Pinyin dễ đọc, thống nhất Story Bible):** Giữ tên Pinyin gọn gàng không dấu thanh (ví dụ: `Lin Wanqing` → gọi xen kẽ `Wanqing`, `Lu Chen`, `Su Wan`) xuyên suốt tập phim để bám sát phim gốc và giúp `es-MX-DaliaNeural` phát âm tròn vành rõ chữ.

### 3.3. Lệnh Thực thi Song song Việt + Tây Ban Nha
1. Kiểm tra sát cảnh cả 2 kịch bản (bắt buộc `0 errors` cả 2):
   ```powershell
   python pipeline/verify_anchors.py check
   python pipeline/verify_anchors.py --lang es check
   ```
2. Xuất SRT tách vế cho cả 2 ngôn ngữ:
   ```powershell
   python pipeline/assemble.py make_srt
   python pipeline/assemble.py --lang es make_srt
   ```
3. **Chạy TTS SONG SONG 2 tiến trình cùng lúc** (không đụng tài nguyên nhau: Việt dùng CPU ONNX local, Tây Ban Nha dùng async network):
   - Bản Việt (`Ngọc Huyền` 48kHz local):
     ```powershell
     & "D:\final_I2V\TTS_venu\.venv\Scripts\python.exe" "d:\final_I2V\review_tool\tools\run_vieneu_tts.py" --workers 4 --threads 6
     ```
   - Bản Tây Ban Nha (**`es-MX-DaliaNeural`**, `rate=+0%`, ~1 phút/tập):
     ```powershell
     & "C:\Users\Admin\AppData\Local\Programs\Python\Python310\python.exe" "d:\final_I2V\review_tool\tools\run_edge_tts.py" --voice es-MX-DaliaNeural --concurrency 8
     ```
4. Dựng video khớp 100% thời lượng từng giọng đọc (`EXPORT_SPEED = 1.10`, `0` slow-motion), chạy `audit` & `QA` cho từng ngôn ngữ:
   ```powershell
   python -u pipeline/assemble.py audio plan audit beats final
   python -u pipeline/assemble.py --lang es audio plan audit beats final
   python -u pipeline/qa_sheet.py
   python -u pipeline/qa_sheet.py --lang es
   python -u pipeline/qa_tts.py --lang es
   ```
5. Xuất đủ 2 bộ SEO (`output/youtube_seo.txt` tiếng Việt & `output/youtube_seo_es.txt` tiếng Tây Ban Nha với Chapters lấy từ `work/es/plan.json`) rồi mới chạy Bước 6 dọn rác (`work/` tự động dọn sạch luôn cả `work/es/`).
