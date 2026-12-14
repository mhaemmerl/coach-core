# Evidence Base Behind `coach-core`

This document summarises the cross-verified sports-science foundation behind
`coach-core`'s guardrails (`src/coach/validate.py`), state derivation
(`src/coach/state.py`), and planner guidance (`src/coach/planner.py`). It is
written for endurance athletes and contributors who want to understand *why*
each rule exists — and where published evidence ends and coaching practice
begins.

Only peer-reviewed citations linked directly via PubMed, PMC, or DOI are used.
No full-text PDFs are redistributed.

**Evidence grades used throughout:**
- **A** — Meta-analysis, systematic review, or multiple RCTs in trained endurance athletes
- **B** — Single controlled trial, small sample, or closely related population
- **C** — Observational study, mechanistic lab study, consensus statement, or review without meta-analysis
- **D** — Coaching practice or expert opinion without direct trial evidence

---

## 1. Training Intensity Distribution & Interval Design

- **No single intensity distribution is universally superior:** An individual-participant-data network meta-analysis (13 studies, n = 348) found no overall difference between polarized (POL) and pyramidal (PYR) training for VO2max or time-trial performance; recreational athletes tended to benefit slightly more from PYR and competitive athletes from POL ([Rosenblat et al. 2025](https://pubmed.ncbi.nlm.nih.gov/39888556/), Grade A). A cycling-specific meta-analysis (41 studies, n = 797, VO2max ≥ 59 ml/kg/min) likewise found no difference between POL and non-POL, while intervention duration mattered strongly ([Cove et al. 2025](https://pubmed.ncbi.nlm.nih.gov/39788807/), Grade A). A sequential PYR→POL progression outperformed fixed distributions in a 16-week load-matched running RCT (n = 60, [Filipas et al. 2022](https://pubmed.ncbi.nlm.nih.gov/34792817/), Grade B), while pure threshold-only training without high-intensity work tended to underperform ([Neal et al. 2013](https://pubmed.ncbi.nlm.nih.gov/23264537/), [Stöggl & Sperlich 2014](https://pubmed.ncbi.nlm.nih.gov/24550842/), Grade B).
- **Hard-session frequency & spacing:** Most successful 4–12-week cycling RCTs at 6–10 h/week used **2 key sessions/week** ([Seiler et al. 2013](https://pubmed.ncbi.nlm.nih.gov/21812820/), [Sylta et al. 2016](https://pubmed.ncbi.nlm.nih.gov/27300278/), Grade B). Quantitative cardiac-parasympathetic recovery takes <24 h after easy sessions, **24–48 h** after threshold work, and **≥48 h** after HIIT ([Stanley et al. 2013](https://pubmed.ncbi.nlm.nih.gov/23912805/), Grade C).
- **Interval formats & ERG-only trainers:** Aerobic intervals (≥2–4 min, ≥15 min total work) outperform sprint intervals for time-trial performance (+2%, [Rosenblat et al. 2020](https://pubmed.ncbi.nlm.nih.gov/32034701/), Grade A) and central stroke-volume gains ([Rosenblat et al. 2022](https://pubmed.ncbi.nlm.nih.gov/35041180/), Grade A). Mixing formats (e.g., 4×16, 4×8, 4×4 min) yields similar +5–10% gains ([Sylta et al. 2016](https://pubmed.ncbi.nlm.nih.gov/27300278/), Grade B). Crucially for indoor trainers: under **fixed** power targets (ERG mode), **30/15 short intervals** produced more than twice the time >90% VO2max compared with fixed long intervals (420 vs. 178 s, p < 0.01), whereas self-paced maximal efforts eliminated the gap and raised time >90% VO2max in both formats ([Appelhans et al. 2025](https://pubmed.ncbi.nlm.nih.gov/40328438/), Grade C).
- **"Sweet spot" (84–97% FTP):** The label itself is coaching convention without direct RCTs (Grade D); physiologically it sits in the upper heavy domain, where controlled submaximal/moderate interval training (MIT) is effective ([Inglis et al. 2024](https://pubmed.ncbi.nlm.nih.gov/38376995/), [Rønnestad et al. 2025](https://pubmed.ncbi.nlm.nih.gov/41169000/), Grade B).

**How `coach-core` uses this:** `max_consecutive_hard_days` enforces ≥48 h separation when set to `1`; `equipment.trainer_erg_only: true` steers indoor VO2max prescription toward 30/15 intervals and avoids free all-out indoor time trials.

---

## 2. Periodization, Load Modelling, Consistency & Tapering

- **Periodization model is secondary to consistency:** Systematic reviews show no clear advantage of block vs. traditional vs. reverse periodization over 8–12 weeks in trained cyclists ([Galán-Rioja et al. 2023](https://pubmed.ncbi.nlm.nih.gov/36640771/), [González-Ravé et al. 2022](https://pubmed.ncbi.nlm.nih.gov/35445953/), Grade A; [Almquist et al. 2022](https://pubmed.ncbi.nlm.nih.gov/35299664/), Grade B). Rigid 3:1 or 2:1 load-recovery cycles have no RCT support (Grade D).
- **CTL/ATL/TSB & ACWR limitations:** Banister impulse-response parameters (the basis of CTL/ATL/TSB) have wide individual confidence intervals and poor individual predictive validity ([Hellard et al. 2006](https://pubmed.ncbi.nlm.nih.gov/16608765/), [Scarf et al. 2019](https://arxiv.org/abs/1902.02061), Grade C), though TSS tracks group-level threshold gains as load bookkeeping ([Sanders et al. 2017](https://pubmed.ncbi.nlm.nih.gov/28095061/), Grade C). The acute:chronic workload ratio (ACWR) is methodologically flawed ([Impellizzeri et al. 2021](https://pubmed.ncbi.nlm.nih.gov/33332011/), Grade C) and unsuitable as a standalone predictive model ([Ding et al. 2026](https://pubmed.ncbi.nlm.nih.gov/42662491/), Grade C). Fixed weekly 10% ramp rules did not reduce running injuries in an RCT (n = 532, [Buist et al. 2008](https://pubmed.ncbi.nlm.nih.gov/17940147/), Grade B).
- **Minimal maintenance dose during interruptions:** Complete detraining reduces VO2max within 2–4 weeks ([Zheng et al. 2022](https://pubmed.ncbi.nlm.nih.gov/36017396/), Grade A) and drops plasma volume by 5–12% ([Coyle et al. 1986](https://doi.org/10.1152/jappl.1986.60.1.95), [Mujika & Padilla 2000](https://doi.org/10.2165/00007256-200030020-00002), Grade C). By contrast, just **2 sessions/week** or a 33–66% volume cut maintains endurance for weeks as long as **intensity is preserved** ([Spiering et al. 2021](https://pubmed.ncbi.nlm.nih.gov/33629972/), Grade C).
- **Tapering:** Meta-analyses support a **41–60% progressive volume reduction** over **8–14 days** while maintaining intensity and frequency (≤20% cut) for ~2–3% performance gains ([Bosquet et al. 2007](https://pubmed.ncbi.nlm.nih.gov/17762369/), [Wang et al. 2023](https://pubmed.ncbi.nlm.nih.gov/37163550/), Grade A). In lower-volume recreational cyclists (~8.7 h/wk), a 14-day 50% taper did not outperform continued training on lab markers ([de Lange et al. 2025](https://pubmed.ncbi.nlm.nih.gov/40265526/), Grade B, no time trial), suggesting shorter/more moderate tapers (7–10 days) for time-crunched athletes (Grade D).

**How `coach-core` uses this:** `max_weekly_ramp_pct: null` lets athletes replace weekly % ramps with `max_weekly_hours`; the planner prompt treats CTL/ATL/TSB as bookkeeping and instructs minimal-dose intensity during busy weeks.

---

## 3. Durability (Fatigue Resistance) & Pacing

- **Thresholds drop non-linearly with duration:** Even after 2 h at 90% VT1, VT1 power fell ~10% while HR at VT1 rose +9 bpm ([Stevenson et al. 2022](https://pubmed.ncbi.nlm.nih.gov/36127418/), Grade C); the decline is often non-linear ([Gallo et al. 2024](https://pubmed.ncbi.nlm.nih.gov/38483635/), Grade C). Because HR *at* VT1 rises while VT1 power falls, holding fresh-state VT1 HR late in a long event stays conservatively *below* fatigued VT1.
- **Work above CP/FTP disproportionately destroys late performance:** In professional cyclists, 2.5–7.5 kJ/kg accumulated *above* CP reduced CP by 2.2–16.2%, while work-matched riding *below* CP had no effect ([Mateo-March et al. 2024](https://pubmed.ncbi.nlm.nih.gov/38604818/), Grade C; acute fatigue systematic review: [Sánchez-Jiménez et al. 2026](https://pubmed.ncbi.nlm.nih.gov/40613880/), Grade A). Anaerobic work capacity (`W'`) shrinks 23–50% during prolonged riding and is **not** spared by carbohydrates ([Clark et al. 2019](https://pubmed.ncbi.nlm.nih.gov/31295069/), [Norte et al. 2026](https://pubmed.ncbi.nlm.nih.gov/42322010/), Grade B).
- **How to train durability:** Direct training-intervention RCTs are still scarce ([Jones & Kirby 2025](https://pubmed.ncbi.nlm.nih.gov/40024804/), Grade D). The two best-supported levers are high carbohydrate intake during prolonged rides (Grade B) and heavy strength training (Grade A/B).

---

## 4. Nutrition, Hydration, LEA & Caffeine

- **Carbohydrate intake:** CHO during endurance exercise improves performance robustly ([Bourdas et al. 2021](https://pubmed.ncbi.nlm.nih.gov/34959776/), [Ramos-Campo et al. 2023](https://pubmed.ncbi.nlm.nih.gov/37449467/), Grade A). At 90–120 g/h, glucose/maltodextrin:fructose ratios near **1:0.8** raise exogenous oxidation and reduce GI distress vs. 2:1 ([O'Brien et al. 2013](https://pubmed.ncbi.nlm.nih.gov/23949097/), [Podlogar et al. 2022](https://pubmed.ncbi.nlm.nih.gov/35951130/), Grade B). In 3–4 h cycling trials, 100–120 g/h preserved late CP and time-trial power better than 60 g/h ([Norte et al. 2026](https://pubmed.ncbi.nlm.nih.gov/42322010/), [Mazza et al. 2026](https://pubmed.ncbi.nlm.nih.gov/42841583/), Grade B) and spared liver glycogen ([Morton et al. 2026](https://pubmed.ncbi.nlm.nih.gov/41759826/), Grade C). Amateur cyclists frequently under-consume planned race CHO by ~16–17% ([Lanpir et al. 2025](https://pubmed.ncbi.nlm.nih.gov/41054247/), Grade C).
- **Gut training:** Reduces GI symptoms across small trials ([Martinez et al. 2023](https://pubmed.ncbi.nlm.nih.gov/37061651/), Grade A — 8 studies, 1 cycling; [Cox et al. 2010](https://pubmed.ncbi.nlm.nih.gov/20466803/), Grade B).
- **Hydration & sodium:** Drinking improves >2 h cycling performance (+3.2%, [Holland et al. 2017](https://pubmed.ncbi.nlm.nih.gov/28497286/), Grade A). Over-drinking with weight gain drives exercise-associated hyponatremia ([Hoffman & Stuempfle 2015](https://pubmed.ncbi.nlm.nih.gov/25551404/), Grade C); 100% sweat-sodium replacement showed no advantage over moderate intake ([McCubbin & Costa 2024](https://pubmed.ncbi.nlm.nih.gov/37944507/), Grade B).
- **Train-low & LEA/REDs:** Periodic train-low/sleep-low yields no performance advantage in trained athletes (SMD 0.17, p = 0.29, [Gejl & Nybo 2021](https://pubmed.ncbi.nlm.nih.gov/34001184/), Grade A) and impairs bone markers ([Fensham et al. 2022](https://pubmed.ncbi.nlm.nih.gov/35869933/), Grade B). Low energy availability is widespread even in male athletes (49.4% across mixed sports, [Gallant et al. 2025](https://pubmed.ncbi.nlm.nih.gov/39485653/), Grade C) and linked to low lumbar BMD in road cyclists ([Olmedillas et al. 2012](https://pubmed.ncbi.nlm.nih.gov/23256921/), Grade A; [Keay et al. 2018](https://pubmed.ncbi.nlm.nih.gov/30364549/), Grade C).
- **Caffeine:** Improves time-trial performance by ~2.26% and mean power by ~2.92% ([Southward et al. 2018 / Erratum](https://pubmed.ncbi.nlm.nih.gov/30094798/), Grade A). Habitual intake does not blunt acute effects; `<3` and `3–6 mg/kg` work equally well while `>6 mg/kg` is not statistically significant ([Carvalho et al. 2022](https://pubmed.ncbi.nlm.nih.gov/35536449/), Grade A).

**How `coach-core` uses this:** The planner prompt automatically reminds athletes to include a carbohydrate fuelling note on rides ≥150 min.

---

## 5. Performance Testing, Zones & Indoor vs. Outdoor

- **FTP20, CP, and MLSS are not interchangeable:** CP averages +12.4 W above MLSS with wide individual limits of agreement (−19 to +44 W, [Micheli et al. 2025](https://pmc.ncbi.nlm.nih.gov/articles/PMC11927562/), Grade A; [Borszcz et al. 2024](https://pubmed.ncbi.nlm.nih.gov/38781475/), Grade A). FTP20 is reliable (CV ~2.9%, [Klitzke Borszcz et al. 2020](https://pubmed.ncbi.nlm.nih.gov/31952081/), Grade B) but often sits above MLSS (median TTE ~42 min, [Sitko et al. 2022](https://pubmed.ncbi.nlm.nih.gov/35835698/), Grade B). Commercial 1-min ramp multipliers (0.75 × MAP) and submaximal `eFTP` algorithms lack peer-reviewed validation (Grade D), and non-maximal training systematically underestimates CP ([Pallarés et al. 2022](https://pubmed.ncbi.nlm.nih.gov/35894875/), Grade C).
- **Zones & decoupling:** Fixed % FTP percentages often miss individual physiological domain boundaries ([Jamnick et al. 2020](https://pubmed.ncbi.nlm.nih.gov/32729096/), Grade C); combine power with HR and RPE. Within-ride HR decoupling tracks VT1 decline during steady prolonged cycling (`r_rm = −0.76`, [Rothschild et al. 2025](https://pmc.ncbi.nlm.nih.gov/articles/PMC12479576/), Grade B), but is confounded by heat and dehydration ([Montain & Coyle 1992](https://pubmed.ncbi.nlm.nih.gov/1447078/), Grade B). Standardized submaximal cycle tests (e.g., LSCT) provide low-fatigue monitoring ([Capostagno et al. 2016](https://pubmed.ncbi.nlm.nih.gov/27701968/), Grade A).
- **Indoor vs. outdoor:** With adequate frontal airflow (≥16 km/h) and habituation, indoor and outdoor 20-min power match closely; still air costs ~15–18 W ([Bright et al. 2023](https://pubmed.ncbi.nlm.nih.gov/36989528/), [Jeffries et al. 2019](https://pubmed.ncbi.nlm.nih.gov/30859858/), Grade B). Different power meters/trainers commonly differ by 2–5% ([Maier et al. 2017](https://pubmed.ncbi.nlm.nih.gov/28482367/), Grade B).

---

## 6. Recovery, 7-Day Wellness Trends, Sleep & Illness

- **7-day trends & subjective readiness beat single-day wearable cutoffs:** HRV-guided training reduces non-responders and improves submaximal thresholds ([Düking et al. 2021](https://pubmed.ncbi.nlm.nih.gov/34489178/), [Manresa-Rocamora et al. 2021](https://pubmed.ncbi.nlm.nih.gov/34639599/), Grade A), but consumer wearables have 6–16% HRV error ([Dial et al. 2025](https://pubmed.ncbi.nlm.nih.gov/40834291/), Grade B) and resting HR does not reliably track chronic overload >2 weeks ([Bosquet et al. 2008](https://pubmed.ncbi.nlm.nih.gov/18308872/), Grade A). Subjective fatigue/readiness is more sensitive than single objective biomarkers ([Saw et al. 2016](https://pubmed.ncbi.nlm.nih.gov/26423706/), Grade A).
- **The "false fitness" trap:** Functional overreaching can *lower* submaximal HR and *speed up* HR recovery while **raising RPE** ([Bellenger et al. 2016](https://pubmed.ncbi.nlm.nih.gov/26888648/), [Roete et al. 2021](https://pubmed.ncbi.nlm.nih.gov/34108275/), Grade A). In 86% of overload/OTS studies with dietary data, low energy/CHO intake was present ([Stellingwerff et al. 2021](https://pubmed.ncbi.nlm.nih.gov/34181189/), Grade C).
- **Sleep:** Short sleep (≤6 h) impairs endurance performance by ~3–6%, especially >30 min ([Craven et al. 2022](https://pubmed.ncbi.nlm.nih.gov/35708888/), [Lopes et al. 2023](https://pubmed.ncbi.nlm.nih.gov/36472094/), Grade A). Continuing to train during short-term sleep restriction protects muscle protein synthesis and mitochondrial function ([Saner et al. 2020](https://pubmed.ncbi.nlm.nih.gov/32078168/), [2021](https://pubmed.ncbi.nlm.nih.gov/33137489/), Grade B — small lab cohort), and a **30–<60 min daytime nap** strongly restores performance (SMD 0.99, [Mesas et al. 2023](https://pubmed.ncbi.nlm.nih.gov/36690376/), Grade A).
- **Respiratory illness:** Systemic symptoms (fever, body aches, chest symptoms) raise race DNF risk 4.9–7.0× ([Gordon et al. 2017](https://pubmed.ncbi.nlm.nih.gov/28404556/), Grade C); follow symptom-guided return-to-training ([Schwellnus et al. 2022](https://pubmed.ncbi.nlm.nih.gov/35863871/), [Jooste et al. 2026](https://pubmed.ncbi.nlm.nih.gov/42321006/), Grade C).

**How `coach-core` uses this:** `coach.icu.get_wellness` and `coach.state.derive_state` compute 7-day rolling HRV, RHR, sleep, readiness, and fatigue against a 60-day baseline and surface them in `coach state` and the planner prompt with explicit warnings against single-day outliers and "false fitness".

---

## 7. Supplementary Running & Single-Run Load Progression

- **Cross-training transfer & muscle damage:** Running supports central aerobic fitness partially ([Tanaka 1994](https://pubmed.ncbi.nlm.nih.gov/7871294/), Grade C) but induces greater eccentric muscle damage than cycling ([Koller et al. 1998](https://pubmed.ncbi.nlm.nih.gov/9638026/), Grade C) and interferes more with Type I fiber hypertrophy during concurrent strength training ([Lundberg et al. 2022](https://pubmed.ncbi.nlm.nih.gov/35476184/), Grade A).
- **Single-run spikes drive injury risk:** In a 5,205-runner prospective GPS cohort (588,071 runs), **single-session jumps >10% above the longest run of the prior 30 days** — not weekly ramp percentages or ACWR — increased overuse injury rates by 52–128% ([Frandsen et al. 2025](https://doi.org/10.1136/bjsports-2024-109380), Grade C).

**How `coach-core` uses this:** `long_run.max_single_jump_pct` in `policy/principles.yaml` enforces a deterministic `[long_run_jump]` cap against `longest_run_s_28d`.

---

## 8. Heavy Strength Training for Endurance Athletes

- **Real performance, economy & durability benefits:** Cycling-specific and endurance meta-analyses confirm that heavy strength training (≥80% 1RM) improves time-trial performance (ES 0.46–0.52), cycling economy/energy cost (ES 0.35–0.65), and anaerobic power without harming VO2max or threshold ([Llanos-Lagos et al. 2025](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC12881108/), [Berryman et al. 2018](https://pubmed.ncbi.nlm.nih.gov/28459360/), Grade A), and helps preserve late-ride power ([Rønnestad et al. 2011](https://pubmed.ncbi.nlm.nih.gov/19903319/), [Vikmoen et al. 2017](https://pmc.ncbi.nlm.nih.gov/articles/PMC5350167/), [Zanini et al. 2025](https://pubmed.ncbi.nlm.nih.gov/40016936/), Grade B).
- **On-bike low-cadence and core-only are not substitutes:** Imposed low-cadence cycling (<80 rpm) lacks efficacy ([Hansen & Rønnestad 2017](https://pubmed.ncbi.nlm.nih.gov/28095074/), Grade A) because pedal forces stay <54% of maximum ([Barranco-Gil et al. 2024](https://pubmed.ncbi.nlm.nih.gov/38839539/), Grade C); core-only work does not improve cycling power ([Sitko et al. 2024](https://pubmed.ncbi.nlm.nih.gov/38817493/), Grade B).
- **Season structure & interference:** Same-session endurance + strength blunts strength gains (ES −0.66, [Petré et al. 2021](https://pubmed.ncbi.nlm.nih.gov/33751469/), [Schumann et al. 2022](https://pubmed.ncbi.nlm.nih.gov/34757594/), Grade A) — separate by ≥6–10 h or place on separate days. After a 10–12-week 2×/week build, **1×/week maintenance** preserves gains ([Rønnestad et al. 2010b](https://pubmed.ncbi.nlm.nih.gov/20799042/), Grade B), while stopping completely loses them ([Rønnestad et al. 2016](https://pubmed.ncbi.nlm.nih.gov/26641569/), Grade B).

**How `coach-core` uses this:** `Sport.STRENGTH` (`WeightTraining` in intervals.icu) is a first-class sport with descriptive targets and an optional `count_strength_in_weekly_cap` toggle in `policy/principles.yaml`.
