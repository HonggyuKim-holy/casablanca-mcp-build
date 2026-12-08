# 서체 크레딧 · 라이선스

이 팩의 서체는 모두 SIL Open Font License 1.1(OFL) 서체를 잘라 낸 하위 집합이다.
서체마다 라이선스 원문을 이 폴더 아래 같은 이름 폴더에 둔다.

예약 이름(Reserved Font Name)이 있는 서체는 고친 판(하위 집합)에 원래 이름을 쓸 수 없다(OFL 3조).
그래서 Pretendard 는 「Casa Sans」, Nanum Pen Script 는 「Casa Pen」으로 서체 안 이름과 CSS 이름을 바꿨다.

| 팩 안 이름 | 원 서체 | 저작권자 | 예약 이름 | 라이선스 | 배포처 | 원문 |
|---|---|---|---|---|---|---|
| Casa Sans | Pretendard | Copyright (c) 2021, Kil Hyung-jin · Copyright 2014-2021 Adobe · Copyright (c) 2016 The Inter Project Authors · Copyright 2021 The M+ FONTS Project Authors | Pretendard · Source · Inter · M PLUS 1 | SIL OFL 1.1 | https://github.com/orioncactus/pretendard | pretendard/LICENSE.txt |
| Gowun Batang | Gowun Batang | Copyright 2021 The Gowun Batang Project Authors | 없음 | SIL OFL 1.1 | https://github.com/yangheeryu/Gowun-Batang | gowunbatang/OFL.txt |
| Casa Pen | Nanum Pen Script | Copyright (c) 2010, NHN Corporation | Nanum · Naver Nanum · NanumGothic · NanumMyeongjo · NanumBrush · NanumPen(및 Naver 붙은 이름) | SIL OFL 1.1 | https://github.com/google/fonts/tree/main/ofl/nanumpenscript | nanumpenscript/OFL.txt |
| Noto Serif TC | Noto Serif TC | Copyright 2012 Google Inc. | 없음 | SIL OFL 1.1 | https://github.com/google/fonts/tree/main/ofl/notoseriftc | notoseriftc/OFL.txt |
| LXGW WenKai TC | LXGW WenKai TC | Copyright 2024 The LXGW WenKai Project Authors | 없음 | SIL OFL 1.1 | https://github.com/lxgw/LxgwWenkaiTC | lxgwwenkaitc/OFL.txt |
| Bodoni Moda | Bodoni Moda | Copyright 2020 The Bodoni Moda Project Authors | 없음 | SIL OFL 1.1 | https://github.com/indestructible-type/Bodoni | bodonimoda/OFL.txt |

원본 파일은 renderer/_fonts_src_OFL/ 에 있다(공식 배포처에서 받은 그대로).
다시 만들기: `python tools/build_pack_fonts.py`
