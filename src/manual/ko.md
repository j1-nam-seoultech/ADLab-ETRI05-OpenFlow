# ETRI 0.5 µm 12트랙 표준셀 오픈소스 툴 사용 안내서

{{pkg}} · {{date}}

이 안내서는 4비트 카운터라는 작은 설계 하나를 이 패키지가 지원하는 오픈소스 툴로 끝까지 진행해 봅니다.
진행 순서는 다음과 같습니다.

- Yosys와 OpenSTA로 RTL 시뮬레이션, 합성, 게이트 수준 시뮬레이션, 정적 타이밍 분석
- ngspice로 셀의 트랜지스터 수준 시뮬레이션
- magic으로 레이아웃 DRC와 추출
- netgen으로 LVS
- KLayout으로 레이아웃 보기

아래 명령은 모두 이 안내서를 만들 때 패키지에서 실제로 실행한 것이고, 본문의 수치도 그 실행 결과입니다.
명령과 파일은 `examples/counter4/`에 있으며, 그 안의 `run.sh`로 전체를 한 번에 실행할 수 있습니다.

## 1. 준비물

| 툴 | 용도 | 확인한 버전 |
|---|---|---|
| Yosys | RTL·게이트 수준 시뮬레이션, 합성 | {{v_yosys}} |
| OpenSTA (`sta`) | 정적 타이밍 분석 | {{v_sta}} |
| ngspice | 셀의 트랜지스터 수준 시뮬레이션 | {{v_ngspice}} |
| magic 8.3 | 레이아웃, DRC, 추출 | {{v_magic}} |
| netgen 1.5 | LVS | netgen 1.5 |
| KLayout Python 모듈 (`pip install klayout`) | 레이아웃 그림 | {{v_klayout}} |
| Python 3 | 보조 스크립트 | Python 3.9 이상 |

툴은 `PATH`에서 찾습니다. 다른 위치에 설치한 툴을 쓰려면 `run.sh`를 실행하기 전에 `YOSYS`, `STA`,
`NGSPICE`, `MAGIC`, `NETGEN`, `PYTHON` 환경 변수에 경로를 지정하세요.

패키지 압축을 풀고 예제 폴더로 이동합니다.

```bash
unzip ETRI05_12T_openflow_v1.0.zip
cd ETRI05_12T_openflow_v1.0/examples/counter4
```

이 안내서에서 쓰는 패키지 폴더는 다음과 같습니다.

| 폴더 | 내용 |
|---|---|
| `lib/` | Liberty 타이밍: ETRI TT 원본과 25개 PVT 코너 |
| `lef/`, `gds/` | 셀 38개의 추상 레이아웃(LEF)과 전체 레이아웃(GDS) |
| `verilog/` | 셀 기능 모델 |
| `spice/` | ngspice 넷리스트(회로도, ETRI PEX), 코너 모델, 셀 테스트벤치 |
| `magic/`, `netgen/` | magic 공정 파일과 셀, netgen LVS 설정 |
| `def/`, `openroad/` | 배치·배선 예제, OpenROAD용 배선 RC 설정 |
| `doc/` | 데이터북과 셀별 데이터시트 |

## 2. 예제 설계

`counter4.v`는 `en`이 1일 때 숫자를 하나씩 올리고, `rst_n`이 0이면 0으로 지우며, 15에서 `carry`를 1로
만듭니다.

```verilog
{{file:counter4.v}}
```

`tb_counter4.v`가 입력을 넣어 줍니다. Yosys는 합성 가능한 코드만 시뮬레이션할 수 있어서, 자극을
`initial` 블록이 아니라 작은 회로로 만들었습니다. 이 회로는 한 클록 동안(6번째 클록) `en`을 0으로 내립니다.

```verilog
{{file:tb_counter4.v}}
```

## 3. RTL 시뮬레이션 (Yosys)

Yosys의 `sim` 명령이 클록을 토글하고, 첫 클록 동안 리셋을 걸고, VCD 파형 파일을 씁니다.

```bash
yosys -q -p "read_verilog counter4.v tb_counter4.v; prep -top tb_counter4; sim -clock clk -resetn rst_n -n 24 -vcd rtl.vcd"
```

`rtl.vcd`는 GTKWave 같은 파형 뷰어로 열 수 있습니다. `en`이 0인 한 클록 동안 카운터가 멈추고, `q`가 15일
때 `carry`가 1이 됩니다.

![counter4 RTL 시뮬레이션](figures/rtl_waveform.png)

Icarus Verilog 같은 이벤트 구동 시뮬레이터를 쓰면 `initial` 블록이 있는 일반 테스트벤치도 돌릴 수
있습니다. 다만 빌드 서버에 설치되어 있지 않아서 이 안내서에서는 다루지 않습니다.

## 4. 합성 (Yosys)

`synth.tcl`은 설계를 ETRI 셀로 바꿉니다. `dfflibmap`이 Liberty 파일에서 플립플롭을, `abc`가 논리
게이트를, `hilomap`이 상수 셀(tie cell)을 고릅니다.

```tcl
{{file:synth.tcl}}
```

```bash
LIB=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_tt.lib yosys -c synth.tcl > synth.log
```

결과는 셀 {{ncells}}개, 면적 {{area}} µm²입니다.

| 셀 | 개수 | 면적 (µm²) |
|---|---|---|
{{rows:cells}}

카운터에 비동기 리셋이 있어서 플립플롭으로 DFFSRX1이 쓰였고, 쓰지 않는 set 입력은 TIEHIX1로 1에
묶였습니다. 합성된 넷리스트는 `counter4.yosys.v`에 저장됩니다.

## 5. 게이트 수준 시뮬레이션 (Yosys)

합성된 넷리스트를 같은 자극으로 시뮬레이션합니다. `read_liberty`가 셀마다 Liberty의 기능 식을
시뮬레이션 모델로 바꿔 줍니다.

```text
{{file:gate_sim.ys}}
```

```bash
yosys -q -s gate_sim.ys
python3 vcd_compare.py rtl.vcd gate.vcd q carry
```

`vcd_compare.py`는 두 파형을 클록 상승 에지마다 비교합니다. 결과: 에지 {{vcd_edges}}개, {{vcd_result}}.

## 6. 정적 타이밍 분석 (OpenSTA)

`counter4.sdc`는 클록 주기 20 ns, 입출력 지연 2 ns, 입력 전이 시간 0.5 ns, 출력 부하 0.05 pF를
정합니다.

```tcl
{{file:counter4.sdc}}
```

`sta.tcl`은 Liberty 코너 하나(`LIB`)와 넷리스트, 제약 조건을 읽어 최악 경로를 보고하고, 이어서
플립플롭 사이 경로만 따로 보고합니다.

```tcl
{{file:sta.tcl}}
```

```bash
for c in tt ss_4p50v_85c ff_5p50v_m40c; do
  LIB=../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_$c.lib sta -no_splash -exit sta.tcl > sta_$c.rpt
done
```

| 코너 | 최악 setup (ns) | 최악 hold / removal (ns) | 플립플롭 setup (ns) | 플립플롭 hold (ns) |
|---|---|---|---|---|
{{rows:sta}}

모든 여유(slack)가 양수입니다. 최악 hold 값은 리셋 핀에서 나오고, 최악 setup도 플립플롭 setup보다 작은
코너에서는 리셋 핀에서 나옵니다. `rst_n`은 입력 지연이 2 ns인 비동기 입력이라서, OpenSTA가 리셋 해제 시점을
클록과 비교하기 때문입니다(DFFSRX1의 recovery와 {{min_check}} 검사). 플립플롭 사이 hold 경로는 여유가 훨씬
큽니다. SS에서는 셀이 느려 removal 요구 시간이 길어지므로 removal 여유가 가장 작습니다.

이 분석은 배치 전 분석이라 배선을 이상적으로 봅니다. 배치 후 타이밍을 보려면 `read_sdc` 다음에
`read_spef`로 배선 기생 성분을 읽으세요. `examples/shift_reg_8bit/`에 typical, best, worst RC 코너의 SPEF를
쓰는 예가 있습니다. 25개 PVT 코너 중 다른 것을 쓰려면 파일 이름만 바꾸면 됩니다. 이름 형식은
`<공정>_<전압>v_<온도>c`입니다. 공정은 tt, ss, ff, sf, fs, 전압은 4p50, 5p00, 5p50, 온도는 m40, 27,
85입니다.

## 7. 셀 시뮬레이션 (ngspice)

`inv_delay.sp`는 INVX1을 ETRI 추출 넷리스트와 ETRI TT 모델로 시뮬레이션합니다. 조건은 입력 전이 {{inv_slew}} ns,
부하 {{inv_load}} pF로, Liberty 표에 있는 지점 하나입니다.

```spice
{{file:inv_delay.sp}}
```

```bash
ngspice -b inv_delay.sp > inv_delay.log
```

| | ngspice (ns) | Liberty TT (ns) | 차이 |
|---|---|---|---|
| 하강 지연 (tpHL) | {{tphl}} | {{lib_fall}} | {{d_fall}} |
| 상승 지연 (tpLH) | {{tplh}} | {{lib_rise}} | {{d_rise}} |

![ngspice의 INVX1 입력과 출력](figures/inv_delay.png)

ETRI 모델은 ACM=2를 쓰는 HSPICE 모델 카드입니다. ngspice에는 ACM이 없어서, 회로도 넷리스트
`spice/etri05_12t.spice`에 접합 면적과 둘레를 직접 적어 두었습니다. PEX 넷리스트에는 접합 용량이 이미
들어 있습니다. `spice/tb/`에는 셀마다 기능 테스트벤치가 있습니다. 예를 들면 다음과 같습니다.

```bash
cd ../../spice/tb && ngspice -b tb_NAND2X1_pex.sp
```

## 8. 레이아웃 DRC와 추출 (magic)

`magic_nand2.tcl`은 패키지 공정 파일로 NAND2X1을 불러와 DRC를 돌리고 SPICE 넷리스트를 추출합니다.

```tcl
{{file:magic_nand2.tcl}}
```

```bash
magic -dnull -noconsole -rcfile ../../magic/etri05.magicrc magic_nand2.tcl > magic.log
```

DRC 오류: {{drc}}개. 추출한 넷리스트는 `NAND2X1.spice`입니다. 화면을 보며 작업하려면
`magic -rcfile ../../magic/etri05.magicrc NAND2X1`로 시작하세요. magic DRC는 ETRI 규칙 중 일부(폭, 간격,
감쌈)만 구현합니다. 사인오프 DRC는 ETRI Calibre 덱으로 하세요.

![NAND2X1 레이아웃 (패키지 GDS를 KLayout으로 본 화면)](figures/nand2x1.png)

## 9. LVS (netgen)

netgen이 추출한 넷리스트를 패키지의 회로도 넷리스트와 비교합니다.

```bash
netgen -batch lvs "NAND2X1.spice NAND2X1" "../../spice/etri05_12t.spice NAND2X1" ../../netgen/etri05_setup.tcl lvs.out
```

결과: {{lvs_text}}. 셀 5개(NOR2X1, AOI21X1, OAI21X1, OAI22X1, TBUFX2)는 직렬 트랜지스터의 순서나 게이트
분할만 회로도와 다릅니다. ETRI Calibre 덱은 게이트 인식 기능으로 이를 같은 회로로 보지만, netgen은 차이로
보고합니다.

## 10. 레이아웃 보기 (KLayout)

`klayout_view.py`는 KLayout Python 모듈로 NAND2X1 셀과, 패키지에 들어 있는 배치·배선 예제
(`def/shift_reg_8bit.def`와 LEF 파일, 셀 GDS)를 그림으로 그립니다.

```bash
python3 klayout_view.py
```

![DEF로 불러온 배치·배선 예제](figures/def_example.png)

직접 만든 설계를 OpenROAD로 배치·배선하려면 패키지의 LEF 파일과 `openroad/etri05_rc_<corner>.tcl`의 배선
RC 설정을 쓰세요. 이 RC 값은 ETRI 금속 적층 자료에서 typical, best, worst별로 만든 것입니다. 빌드 서버에는
OpenROAD가 없어서, 부록 B의 일반적인 명령은 여기서 검증하지 않았습니다.

## 11. 문제 해결

| 문제 | 해결 방법 |
|---|---|
| 이메일에 zip을 첨부하면 거부됨 | Gmail 등은 zip 안에 든 `.lib` 파일도 막습니다. 파일 공유 링크로 보내세요. |
| `netgen`이 `libtcl`을 찾지 못함 | Tcl 라이브러리 폴더를 `LD_LIBRARY_PATH`에 추가하세요. |
| `sta: command not found` | OpenSTA는 배포판 패키지가 없는 경우가 많습니다. 소스에서 빌드한 뒤 `STA`를 지정하세요. |
| magic이 셀을 찾지 못함 | `-rcfile ../../magic/etri05.magicrc`로 시작하세요. 공정 파일을 읽고 `magic/mag`를 경로에 추가합니다. |
| ngspice가 `acm` 관련 경고를 냄 | 정상입니다. 모델이 HSPICE ACM=2 형식이기 때문입니다. 위처럼 `spice/etri05_12t.spice`나 PEX 넷리스트를 쓰세요. |
| 툴마다 slack이 다름 | 먼저 배선 모델(이상 배선, SPEF, 층별 RC)이 같은지 비교하세요. |

## 부록 A. 셀 목록

| 셀 | 기능 (Liberty) | 면적 (µm²) |
|---|---|---|
{{rows:celllist}}

## 부록 B. OpenROAD 흐름 개요 (미검증)

```tcl
read_lef ../../lef/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_tech.lef
read_lef ../../lef/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std.lef
read_liberty ../../lib/NSPL_0p5um_Digital_CMOS_2P3M_5V_V1p1_12T_std_tt.lib
read_verilog counter4.yosys.v
link_design counter4
read_sdc counter4.sdc
source ../../openroad/etri05_rc_typical.tcl
initialize_floorplan -utilization 50 -site core
place_pins -hor_layers MET3 -ver_layers MET2
global_placement
detailed_placement
global_route
detailed_route
estimate_parasitics -global_routing
report_checks
```

사이트 이름(`core`)과 배선 방향(MET2 세로, MET3 가로)은 tech LEF에서 가져왔습니다.
