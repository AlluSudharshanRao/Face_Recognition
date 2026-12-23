# Face recognition market scan: competitors, India focus

Research date: 22 December 2026. Every claim has a source link. Three claims were checked a second time at the original source: the InsightFace licence, the AWS change and the dates of the DPDP Rules (official PIB note: notified on 14 November 2025, with eighteen months for phased compliance). Vendor numbers are **marketing claims** unless they come from an independent tester such as NIST. "Not verified" means we could not confirm it from a primary source.

---

## 1. Summary

1. **India has many face recognition vendors, but they serve three separate markets.** These are (a) attendance and door-access terminals (Matrix, eSSL, Mantra, plus imported brands such as Hikvision and ZKTeco), (b) police and enterprise CCTV analytics (Staqu, Videonetics, Innefu, FaceTagr), and (c) KYC and identity checks (HyperVerge). None of them sells a self-hosted, privacy-first doorbell or entrance product like ours.
2. **Consumer doorbells that name the visitor are mostly not available in India.** Ring is not sold in India. Google says familiar-face availability depends on region, and we could not confirm it for India. The Tapo D260 and Aqara G4 have no confirmed India launch. In the Qubo and CP Plus doorbells we found person detection, video calls and a face-recognition demo, but no confirmed "named visitor" feature. This is a gap in the market.
3. **Almost every competitor has three things we lack:** anti-spoofing (liveness), a phone app with push alerts, and a web dashboard.
4. **Most CCTV analytics players can read live camera streams (RTSP/ONVIF)**, either directly or through an edge box. We only accept pushed photos and clips.
5. **Global cloud APIs are restricted or shrinking.** Google Cloud Vision does not identify people. Azure Face identification is "Limited Access" and needs Microsoft approval. AWS closed Rekognition Streaming Video to new customers on 30 April 2026. Self-hosting is a real advantage here.
6. **Our face model is a legal blocker for commercial use.** InsightFace's README says its pretrained models are for non-commercial research only, and its 24 November 2025 update asks anyone who wants to use buffalo_l to contact InsightFace for licensing. This must be settled before selling.
7. **Accuracy claims in this market are mostly not comparable.** Terminal vendors quote "over 99%" or "under 1 second" without saying how they measured it. Only NIST results are independent. A few Indian vendors have taken part in NIST tests (FaceTagr, Videonetics, Mantra, HyperVerge).
8. **Typical speed claims:** terminals quote 0.2–1 second on the device itself, against small, pre-registered groups of faces. Our end-to-end upload time is a different measurement and must be reported separately.
9. **India's DPDP Act 2023 applies to face data** (there is no special "biometric" category). The Rules were notified in November 2025, and the core duties start on 13 May 2027. Until then the older IT Act SPDI Rules still treat biometrics as sensitive data.
10. **Where we can lead:** on-premise data (no cloud), erase-on-request and 30-day expiry built in, grouping each visit into one event, multi-face and video tracking, and an open API. If we add liveness, an app or push alerts, and RTSP input, we cover the table stakes.

---

## 2. Competitors

### 2a. Indian companies

| Company (HQ) | What they sell | Deployment | Liveness | Published price | Speed / accuracy claims | Compliance claims | Sources |
|---|---|---|---|---|---|---|---|
| **Staqu Technologies – JARVIS** (Gurugram) | AI video analytics on existing CCTV: face recognition for blacklisted people, cross-camera re-identification, retail footfall, intrusion. Since Sep 2025 also sold to enterprises through INTIN. | Cloud and on-premise (company FAQ). Camera-agnostic, ONVIF. | Not stated | No | None published | "STQC compliance" mentioned; no ISO or DPDP claims on the site | [staqu.com](https://staqu.com/); [Tribune/INTIN, Sep 2025](https://www.tribuneindia.com/news/business/intin-announces-jarvis-by-staqu-an-ai-complement-to-convert-your-existing-cctvs-into-sales-revenue); [EFY](https://www.electronicsforu.com/india-corner/traditional-cctv-cameras-turning-into-intelligent-eyes); [Business Insider 2019 (prisons)](https://www.businessinsider.in/staqu-launches-jarvis-an-artificial-intelligence-video-analytics-platform-for-india-prisons/articleshow/71955239.cms) |
| **Videonetics** (Kolkata) | Video management system (VMS), Face Recognition System ("track faces across multiple cameras in real time"), traffic management, VSaaS | Cloud (VSaaS); on-premise and edge not stated on the home page | Not stated | No | None on site. Took part in NIST FRVT 1:1 in 2019; no current ranking found | ONVIF full member. No ISO, STQC or DPDP claim on the home page. | [videonetics.ai](https://www.videonetics.ai/); [NIST FRVT report Nov 2019](https://www.nist.gov/system/files/documents/2019/11/20/frvt_report_2019_11_19_0.pdf) |
| **FaceTagr** (Chennai) | Edge face SDK/API (1:1, 1:N, passive liveness), NBOX edge gateway for RTSP/ONVIF CCTV, FaceTyck offline attendance app, hiring-identity checks. Police apps in Tamil Nadu. | Edge, on-premise, air-gapped; hosted option on "SOC 2 audited infrastructure" | ✓ passive | No | Claims "NIST FRTE 1:N Validated (99.91%)" (not cross-checked against NIST tables). Press reports ~3 s to verify a face against an ID. | Claims ISO 27001 certified | [facetagr.com](https://www.facetagr.com/); [Biometric Update 2023](https://www.biometricupdate.com/202306/india-using-face-biometrics-to-fight-fraud-in-voting-and-mobile-registration); [Biometric Update Sep 2026](https://www.biometricupdate.com/202609/facetagr-offers-facial-recognition-to-id-missing-nepal-flood-victims) |
| **Innefu Labs – AI Vision** (New Delhi) | Surveillance video analytics with face recognition, crowd analysis, privacy masking. Used by Delhi Police (2020 riots investigations). | Not stated for AI Vision | Not stated | No | None published | None for AI Vision. Rights groups have raised concerns about police use. | [innefu.com](https://www.innefu.com/); [The Wire](https://thewire.in/rights/delhi-police-ai-facial-recognition) |
| **Matrix Comsec – COSEC ARGO FACE** (Vadodara) | Face door controllers for attendance and access. FACE300: 100,000 users, 200,000 face templates, group recognition (4 people at 2 m). | On-device terminal plus on-premise software | Not stated on FACE300 page | No (resellers only) | Matrix page: 1:1 < 0.5 s, 1:N < 1 s (seen in search results, page not fetched directly) | Certificate logos only (CE, FCC, BIS, etc.); "Make in India" logo | [FACE300 page](https://www.matrixcomsec.com/lp/argo-face300.html); [Matrix face attendance page](https://www.matrixcomsec.com/lp/face-recognition-attendance-system.html); [FACEM spec sheet](https://matrixcomsec.com/wp-content/uploads/2023/07/Matrix-COSEC-ARGO-FACEM-Technical-Specifications.pdf) |
| **Mantra Softech** (Ahmedabad) | Face terminals for attendance/access (BioNIC series), Aadhaar face devices. BioNIC Xtreme FX: 1:N up to 50,000 faces, RGB + near-infrared camera. | On-device, "zero cloud dependency"; 4G sync | ✓ (photo, video, 3D-mask spoof rejection claimed) | No | Xtreme FX: "sub-300ms recognition"; >99.9% accuracy normal light, >95% outdoors (claims, no FAR/FRR given). Joined NIST 1:1 and 1:N tests in 2021. | CE, RoHS, IP65; says it is STQC-certified for Aadhaar devices | [BioNIC Xtreme FX](https://www.mantratec.com/Face-Recognition-Attendance-System-BioNIC-Xtreme-FX); [Biometric Update Dec 2021](https://www.biometricupdate.com/202112/mantra-softech-joins-nist-facial-recognition-tests-for-verification-and-identification) |
| **eSSL Security** (Bengaluru) | Face attendance/access terminals (AiFace Mars, Venus, Jupiter etc.) | On-device; "eSSL Cloud" exists but is not described | ✓ "photographs or masks" blocked (claim) | Reseller listings roughly ₹2,500–₹18,980 (inconsistent, not verified) | Face verified in "less than 1 Sec" (claim) | Not stated | [esslsecurity.com/face](https://www.esslsecurity.com/face); [IndiaMART listing](https://m.indiamart.com/proddetail/essl-aiface-mars-access-control-system-2851728514797.html) |
| **Truein** (Pune/Bengaluru) | Cloud face-attendance SaaS: selfie clock-in app, kiosk mode, geofencing, offline capture | Cloud SaaS with offline device mode | ✓ "Anti-Spoofing & Buddy Punch Prevention" | **Yes:** ₹250/user/yr (Time Capture) or ₹350/user/yr (Advanced) + ₹49,000/yr base; Enterprise custom | No figures | Page text names none; footer badges look like GDPR/ISMS/SOC logos (not verified) | [truein.com/pricing](https://truein.com/pricing) |
| **HyperVerge** (Bengaluru) | KYC: face match, passive liveness, face de-duplication, video KYC. Won IndiaAI Face Authentication Challenge (Mar 2026) for exam-impersonation checks. | Not stated on site (cloud API in practice; not verified) | ✓ ISO 30107-3 Level 2 (claim) | No | Reported 4th on NIST paperless-travel leaderboard (2022). Claims "2B +" verifications. | SOC 2, ISO 27018, GDPR badges on site | [hyperverge.co](https://hyperverge.co/); [Biometric Update Mar 2026](https://www.biometricupdate.com/202603/hyperverge-wins-indiaai-face-authentication-challenge); [Biometric Update Feb 2022](https://www.biometricupdate.com/202202/hyperverge-impresses-in-nist-biometric-identification-paperless-travel-tests) |

Context: UIDAI (Aadhaar) ran a face SDK benchmarking challenge in 2025–26. The face-category winners were Innovatrics, IDBio and Neurotechnology, all non-Indian ([Biometric Update, Jun 2026](https://www.biometricupdate.com/202606/idbio-joins-neurotechnology-innovatrics-with-gold-in-uidai-biometrics-competition)).

### 2b. Global API / cloud / self-hosted providers

| Provider | Status (late 2026) | Features | Price (published) | Notes | Sources |
|---|---|---|---|---|---|
| **AWS Rekognition** | Active. **Streaming Video and Bulk Image Analysis closed to new customers from 30 Apr 2026**; image face APIs unaffected. | Detect, compare (1:1), search collections (1:N), Face Liveness | US East examples: $0.001/image for first 1M Group-1 calls (CompareFaces, SearchFacesByImage…), falling to $0.0004. Face storage $0.00001/face/month. Liveness examples $0.015/check falling to $0.010. Free tier 1,000 images/month for 12 months. | Recommends a ≥99% similarity threshold plus human review for law enforcement. Says not to use its results for autonomous decisions where human analysis is needed. | [Pricing](https://aws.amazon.com/rekognition/pricing/); [Availability changes](https://docs.aws.amazon.com/rekognition/latest/dg/rekognition-availability-changes.html); [Public safety guidance](https://docs.aws.amazon.com/rekognition/latest/dg/considerations-public-safety-use-cases.html) |
| **Azure AI Face (Microsoft)** | Active but **identification/verification are Limited Access**. You must apply, only Microsoft-managed customers are eligible, and use by or for US police is prohibited. Emotion and gender attributes were retired. | Detect (open), identify/verify (gated), liveness (GA Jan 2025) | Free tier 30,000 transactions/month (20/min). Standard prices did not render on the official page. Liveness was $15 per 1,000 at its 2024 launch. | Page updated 19 Oct 2026 | [Limited Access](https://learn.microsoft.com/legal/cognitive-services/computer-vision/limited-access-identity); [Pricing](https://azure.microsoft.com/en-us/pricing/details/cognitive-services/face-api/); [Liveness pricing 2024](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/announcing-face-api-liveness-pricing/4066296); [What's new](https://learn.microsoft.com/en-au/Azure/ai-services/face/whats-new-face) |
| **Google Cloud Vision** | Active, but **does not do face recognition or identify individuals** | Face detection, landmarks, emotion likelihoods only | n/a for recognition | Not a competitor for 1:N | [Docs](https://docs.cloud.google.com/vision/docs/detecting-faces) |
| **Face++ (Megvii, China)** | Active | Detect, compare (1:1), search (1:N), offline SDKs; pay-as-you-go, QPS plans, licensing | Official page lists plan types but prices did not render. Third parties report ~$0.002 per search call (**not verified**). | Chinese vendor; procurement and geopolitical risk for some Indian buyers (our inference) | [Pricing page, Sep 2026](https://www.faceplusplus.com/v2/pricing/) |
| **Luxand.cloud** | Active | Face API incl. recognition and liveness in all plans | $9/month (1,500 requests) to $1,949/month (2.5M requests). On-premise not mentioned on the pricing page. | Cheap cloud API | [luxand.cloud/pricing](https://luxand.cloud/pricing) |
| **Paravision** (US) | Active | SDK and Docker containers, edge SDKs (NVIDIA, Ambarella, Hailo, Rockchip), anti-spoofing | Not published | Led the "visa-to-border" scenario in NIST FRTE 1:N (Sep 2026 results) | [Paravision](https://paravision.ai/product/face-recognition); [Biometric Update, Sep 2026](https://www.biometricupdate.com/202609/new-nist-frte-1n-results-illustrate-facial-recognition-accuracys-multidimensionality) |
| **CompreFace** (Exadel, open source) | Latest release found v1.2.0 (Aug 2023); activity appears low | Self-hosted Docker REST API: recognition, verification, detection, mask, age/gender; web UI | Free (Apache 2.0) | Closest open-source "self-hosted API" alternative | [Releases](https://github.com/exadel-inc/CompreFace/releases); [SourceForge mirror](https://www.sourceforge.net/projects/compreface/files/v1.2.0) |
| **Frigate NVR** (open source) | Face recognition added in v0.16 (2025); v0.17 exists | Self-hosted NVR reading RTSP streams; names known faces in the UI and notifications; small CPU model (FaceNet) or large GPU model (ArcFace) | Free | Popular with home users; no liveness mentioned | [Docs](https://docs.frigate.video/configuration/face_recognition); [ID Tech](https://idtechwire.com/frigate-0-16-adds-facial-and-license-plate-recognition-to-open-source-nvr/) |

### 2c. Consumer doorbells/cameras and access terminals (India relevance)

| Product | Face recognition? | Sold in India? | Price | Notes | Sources |
|---|---|---|---|---|---|
| **Qubo (Hero Electronix)** smart cameras and Video Doorbell Pro | App lists "Face Recognition" among AI features (indoor camera). The Doorbell Pro review mentions only motion alerts and a visitor log. | ✓ | Doorbell Pro ₹7,990 (Nov 2025) | Indian brand; microSD local storage | [App Store (IN)](https://apps.apple.com/in/app/qubo/id1438634467); [Business Today review, 3 Nov 2025](https://www.businesstoday.in/technology/reviews/story/qubo-video-doorbell-pro-review-smart-security-that-fits-indian-homes-500478-2025-11-03) |
| **CP Plus** L23 Wi-Fi doorbell | ✗ on the doorbell listing (PIR human detection only). A face-recognition door phone was demonstrated at an expo (date not shown). | ✓ | Retail listings | Largest Indian CCTV brand | [Reliance Digital](https://www.reliancedigital.in/cp-plus-l-23-smartcam-wi-fi-doorbell/p/492796767); [Aditya Group release](https://adityagroup.com/uploads/news/4a0c5b8c-46e3-4786-864a-aa4d0eaedba5.pdf) |
| **EZVIZ CS-DL50FVS Plus** video door lock | ✓ 3D structured-light face unlock, "less than a second" (claim); built-in doorbell camera | ✓ (India launch) | Not verified | Hikvision group consumer brand | [VARINDIA](https://www.varindia.com/news/ezviz-introduces-cs-dl50fvs-plus-smart-video-door-lock-in-india) |
| **Google Nest** cams/doorbell | ✓ "familiar face detection", needs Google Home Premium (formerly Nest Aware). Newer models store face data on the device. | Nest Cam + Nest Aware launched in India via Tata Play in 2022. **Familiar faces in India today: not verified.** | 2022: Nest Aware from ₹3,000/yr | Not available in Illinois | [Google support](https://support.google.com/googlenest/answer/9268625?hl=en); [Google India blog 2022](https://blog.google/intl/en-in/products/hardware/google-nest-cam-battery-and-nest-aware-are-now-available-in-india/) |
| **Ring (Amazon)** | ✓ "Familiar Faces" (US, Dec 2025): up to 50 faces, needs a subscription, unnamed faces deleted after 30 days | ✗ not officially sold in India (Ring support statements on its forum) | n/a | Strong privacy criticism (EFF); blocked in Illinois, Texas, Portland | [Ring blog, Dec 2025](https://ring.com/blog/products-innovation/introducing-familiar-faces-a-new-way-to-see-whos-at-your-front-door); [EFF, Nov 2025](https://www.eff.org/deeplinks/2025/11/legal-case-against-rings-face-recognition-feature); [Ring community](https://community.ring.com/t/ring-skill-not-available-in-india/4220) |
| **TP-Link Tapo D260** doorbell | ✓ local face recognition, profiles stored on the doorbell by default, no extra fee | No India listing found | US$220 / £219.99 | Not available in Illinois or Texas | [Tapo blog, 26 Nov 2026](https://tapo.com/us/blog/doorbell-cameras/doorbell-face-recognition); [T3](https://www.t3.com/home-living/smart-home/tapos-new-4k-video-doorbell-looks-better-than-ever-and-theres-still-no-subscription-fees) |
| **Aqara Video Doorbell G4** | ✓ on-device face recognition | India availability not verified | US$119.99 | HomeKit Secure Video | [MacRumors 2023](https://macrumors.com/2023/03/23/aqara-video-doorbell-g4-homekit) |
| **Hikvision MinMoe** terminals (via Prama Hikvision India) | ✓ access/attendance terminals | ✓ | Marketplace ₹4,500–₹20,000+ (unverified listings) | Claims 0.2 s recognition, ">99%" accuracy, dual-lens anti-spoofing | [Hikvision product page](https://www.hikvision.com/en/products/Access-Control-Products/Face-Recognition-Terminals); [Hikvision 2020 release](https://www.hikvision.com/en/newsroom/latest-news/2020/hikvision-announces-touch-free-minmoe-face-recognition-terminals); [Amazon price tracker](https://www.pricebefore.com/hikvision-ds-k1t342mfwx-face-recognition-biometric-p1201507.html) |
| **ZKTeco SpeedFace** (V3L/V4L/V5L) | ✓ visible-light face terminals with photo/video anti-spoofing | ✓ (resellers ₹24k–40k, unverified) | see left | V4L: verification < 1 s; FAR ≤ 0.01%, FRR ≤ 0.02% (claims) | [ZKTeco V4L](https://www.zkteco.com/en/HybridBiometric4ZM/SpeedFace-V4L); [IndiaMART](https://m.indiamart.com/proddetail/time-attendance-terminal-access-control-terminal-speedface-v5l-22657338773.html) |

(Matrix, Mantra and eSSL terminals are covered in 2a.)

---

## 3. Feature comparison

✓ = yes, ✗ = no, partial, ? = unknown / not stated in sources checked.

| Feature | **Us** | Matrix COSEC | Truein | FaceTagr | Staqu JARVIS | AWS Rekognition | Azure Face | Frigate (OSS) | Tapo D260 |
|---|---|---|---|---|---|---|---|---|---|
| Face detection | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| 1:N identification | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ (approval needed) | ✓ | ✓ |
| Several faces per photo | ✓ | partial (4 at 2 m, FACE300) | ? | ? | ? | ? | ? | ✓ | ? |
| Tell strangers apart / unknown alerts | ✓ | ? | ? | ? | ✓ (blacklist alerts) | partial (build it yourself) | partial | partial | ✓ ("unfamiliar") |
| Group photos of one visit into an event | ✓ | ✗ | ✗ | ? | ? | ✗ | ✗ | ✓ (events) | ? |
| Track faces through video | ✓ (clips) | ✗ | ✗ | ✓ (CCTV) | ✓ (cross-camera) | partial (streaming closed to new customers) | ? | ✓ | ? |
| Liveness / anti-spoofing | ✗ | ? | ✓ | ✓ | ? | ✓ | ✓ | ✗ | ? |
| Live camera stream input (RTSP/ONVIF/NVR) | ✗ | n/a (own camera) | n/a | ✓ (NBOX) | ✓ | ✗ (new customers) | ? | ✓ | n/a (own camera) |
| Phone app | ✗ | ? | ✓ | ✓ | ? | ✗ | ✗ | ? | ✓ |
| Push / real-time alerts | ✗ (log only) | ? | ✓ | ✓ | ✓ | ✗ (DIY) | ✗ (DIY) | ✓ | ✓ |
| Web dashboard | partial (for testing and managing people, Dec 2026) | ? | ? | ? | ✓ (remote live feeds) | partial (console) | partial (console) | ✓ | ✗ (app) |
| Attendance module | ✗ | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ |
| Self-hosted / on-premise | ✓ | ✓ | partial (offline mode) | ✓ | ✓ | ✗ | ✗ | ✓ | ✓ (on device) |
| Cloud offering | ✗ | ? | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ | optional (Tapo Care) |
| Edge hardware | ✗ | ✓ | ✗ | ✓ | ? | ✗ | ✗ | ✗ | ✓ |
| Developer API / SDK | ✓ | ? | ? | ✓ | ? | ✓ | ✓ | ? | ✗ |
| Erase a person / auto-expiry of photos | ✓ (30 days) | ? | ? | ? | ? | ? | ? | ? | ? |
| Published price | n/a | ✗ | ✓ | ✗ | ✗ | ✓ | partial | free | ✓ |
| Independent accuracy test (NIST) | ✗ | ? | ? | ✓ (claimed) | ? | ? | ? | ✗ | ? |
| Security certification (ISO 27001 / SOC 2) | ✗ | ? | ? (badges only) | ✓ ISO 27001 (claim) | ? | AWS-level (not checked) | Azure-level (not checked) | ✗ | ? |
| Face model licensed for commercial use | **✗ (buffalo_l is non-commercial)** | presumably ✓ | presumably ✓ | presumably ✓ | presumably ✓ | ✓ | ✓ | depends on model | presumably ✓ |

Sources: see sections 2a–2c. Sources for our own row: the product description we were given, plus the [InsightFace README](https://github.com/deepinsight/insightface).

---

## 4. Speed and accuracy claims

| Who | Claim | Type | How it was measured | Source |
|---|---|---|---|---|
| Hikvision MinMoe | 0.2 s recognition; accuracy ">99%" | Marketing | Not stated (on device, own gallery) | [Hikvision](https://www.hikvision.com/en/products/Access-Control-Products/Face-Recognition-Terminals) |
| Mantra BioNIC Xtreme FX | "sub-300ms"; >99.9% normal light, >95% outdoors | Marketing | Not stated; no FAR/FRR | [Mantra](https://www.mantratec.com/Face-Recognition-Attendance-System-BioNIC-Xtreme-FX) |
| Matrix ARGO FACE | 1:1 < 0.5 s; 1:N < 1 s (one listing says 1:200,000) | Marketing | Not stated | [Matrix](https://www.matrixcomsec.com/lp/face-recognition-attendance-system.html) |
| eSSL | "less than 1 Sec" | Marketing | Not stated | [eSSL](https://www.esslsecurity.com/face) |
| ZKTeco SpeedFace V4L | < 1 s; FAR ≤ 0.01%, FRR ≤ 0.02% | Marketing, but gives an error-rate pair | Not stated | [ZKTeco](https://www.zkteco.com/en/HybridBiometric4ZM/SpeedFace-V4L) |
| EZVIZ DL50FVS lock | Unlocks in < 1 s | Marketing | Not stated | [VARINDIA](https://www.varindia.com/news/ezviz-introduces-cs-dl50fvs-plus-smart-video-door-lock-in-india) |
| FaceTagr | "99.91%" match rate in NIST FRTE 1:N; ~3 s to verify against an ID card (press) | Vendor claim citing NIST (not cross-checked) | NIST test conditions (claimed) | [FaceTagr](https://www.facetagr.com/); [Biometric Update 2023](https://www.biometricupdate.com/202306/india-using-face-biometrics-to-fight-fraud-in-voting-and-mobile-registration) |
| HyperVerge | 4th on NIST paperless-travel leaderboard (2022); ISO 30107-3 Level 2 liveness | Claim citing independent tests | NIST / iBeta-style lab tests | [Biometric Update 2022](https://www.biometricupdate.com/202202/hyperverge-impresses-in-nist-biometric-identification-paperless-travel-tests); [HyperVerge](https://hyperverge.co/) |
| Paravision | Led NIST FRTE 1:N "visa-to-border" (Sep 2026) | Independent (NIST) | NIST | [Biometric Update](https://www.biometricupdate.com/202609/new-nist-frte-1n-results-illustrate-facial-recognition-accuracys-multidimensionality) |
| NIST FRTE 1:N, all algorithms (Sep 2026) | Median miss rate 0.61% with 640,000 people enrolled, 1.24% at 3M, 2.58% at 6M, 10.34% at 12M; best around 0.05% | Independent | Miss rate (FNIR) while false alarms (FPIR) are held at 0.3% | [Biometric Update](https://www.biometricupdate.com/202609/new-nist-frte-1n-results-illustrate-facial-recognition-accuracys-multidimensionality) |
| InsightFace (our model's authors) | "1st place on the VISA track of NIST-FRVT 1:1" (Oct 2021, Partial FC) | Claim about a research submission, **not** the buffalo_l package we use | NIST | [InsightFace README](https://github.com/deepinsight/insightface) |
| AWS, Azure, Staqu, Videonetics, Innefu, Truein, Qubo | No latency or accuracy numbers published | n/a | n/a | see section 2 |
| **Us** | Laptop load test only; accuracy not measured | Internal | End-to-end over HTTPS | n/a |

### How these numbers are measured (and why they cannot be compared directly)

- **Terminal "recognition time" (0.2–1 s)** is measured on the device, with the person already standing in front of it, against a small pre-registered list (typically 5,000–100,000 faces). It does not include network time. Vendors do not publish the test conditions, so **these figures cannot be reproduced**.
- **"Accuracy >99%" alone is meaningless.** Accuracy is always a trade-off between two errors: wrongly accepting a stranger (FAR/FMR/FPIR) and wrongly rejecting a known person (FRR/FNMR/FNIR). ZKTeco is one of the few vendors here that gives both numbers. None of the vendor numbers say what dataset or lighting they used.
- **NIST is the independent reference.** For 1:1 (verification), it ranks by the miss rate when only 1 in a million impostors is accepted (FNMR at FMR = 10⁻⁶) ([NIST FRTE 1:1](https://pages.nist.gov/frvt/html/frvt11.html)). For 1:N (identification), it reports the miss rate at a fixed false-alarm rate of 0.3% ([Biometric Update](https://www.biometricupdate.com/202609/new-nist-frte-1n-results-illustrate-facial-recognition-accuracys-multidimensionality)). For speed, NIST requires the median time to make a face template to be under **2,000 ms per 640×480 image on one CPU core**, and the median time to compare two templates to be under 0.1 ms ([NIST 1:1 API v6.0.1, 6 Oct 2026](https://pages.nist.gov/frvt/api/FRVT_ongoing_11_api.pdf)). NIST's results also show that error rates rise as the number of enrolled people grows, and that they vary by image type (mugshot, webcam, border camera).
- **For a fair comparison, we should publish:**
  1. Model-only time per face on one CPU core, and separately on a GPU if one is used (comparable to NIST and terminal claims).
  2. End-to-end p50/p95/p99 time from camera upload to result, for 1 face and for several faces per photo, with the hardware stated.
  3. Accuracy on a labelled test set of doorbell-style images: the miss rate for known people at a fixed false-alarm rate for strangers, plus results by lighting (day, night/IR).

---

## 5. India legal context (as of December 2026)

*Summary of public sources, not legal advice.*

- **DPDP Act 2023 and Rules 2025.** The Rules were notified on 13/14 November 2025 ([PIB](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf); [Hogan Lovells](https://www.hoganlovells.com/en/publications/indias-digital-personal-data-protection-act-2023-brought-into-force-)). They take effect in phases:
  - The Data Protection Board took effect immediately.
  - The Consent Manager rules took effect after 12 months (13 November 2026).
  - The **core duties take effect on 13 May 2027**: notice, consent, security, breach reporting and erasure ([Chambers, 1 Dec 2026](https://chambers.com/articles/facial-recognition-in-india-legal-framework-privacy-risks-and-business-compliance)).
  - In early 2026 MeitY proposed shortening some deadlines, mainly for "Significant Data Fiduciaries". We could not confirm that this was finalised ([Chambers](https://chambers.com/articles/meity-plans-to-cut-short-dpdp-compliance-timeline-and-notify-cross-border-restrictions-for-sdfs)).
  - An October 2026 "Removal of Difficulties" order clarified the audit duties of Significant Data Fiduciaries ([India Briefing](https://www.india-briefing.com/news/dpdp-removal-of-difficulties-order-2026-consent-data-audit-47274.html/)).
- **Face data is personal data, with no special category.** The DPDP Act does not create a separate "sensitive/biometric" category, but face images and templates are personal data when they relate to an identifiable person ([Chambers](https://chambers.com/articles/facial-recognition-in-india-legal-framework-privacy-risks-and-business-compliance); [AZB, Aug 2025](https://www.azbpartners.com/bank/biometric-data-regulation-in-india-legal-landscape-and-risks/)). **Until 13 May 2027, the IT Act SPDI Rules 2011 still apply, and they expressly list biometrics as sensitive personal data** (same sources).
- **Consent requirements.**
  - Consent must be free, specific, informed, unconditional and unambiguous, given by a clear action, and as easy to withdraw as to give (Section 6).
  - Each purpose needs a separate, plain-language consent notice ([PIB](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf)).
  - A vague "for security purposes" notice is likely inadequate ([Chambers](https://chambers.com/articles/facial-recognition-in-india-legal-framework-privacy-risks-and-business-compliance)).
  - For employee attendance, the "legitimate use" ground for employment (Section 7) may apply, but this is untested. Offering a non-face alternative is advised (same source).
- **Children.** Processing a child's data needs verifiable consent from a parent or guardian ([PIB](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf)). This matters for doorbells, because children are frequent visitors.
- **Household exemption.** The Act does not apply to data processed by an individual for a personal or domestic purpose (Section 3(c)(i)) ([Bar & Bench FAQ](https://www.barandbench.com/law-firms/view-point/digital-personal-data-protection-act-2023-faqs)).
  - A homeowner's own doorbell may fall under this. A business entrance, a housing society, or a vendor running the service for others likely does not.
  - Cameras that cover public areas are an open question (not verified).
- **Duties and penalties.**
  - Affected people must be told about a breach without delay.
  - Access, correction and erasure requests must be answered within 90 days.
  - Penalties go up to ₹250 crore for failing to keep reasonable security, ₹200 crore for breach-notice or child-data failures, and ₹50 crore for other breaches of the Act ([PIB](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf)).
  - CERT-In rules separately require certain security incidents to be reported within 6 hours ([Chambers](https://chambers.com/articles/facial-recognition-in-india-legal-framework-privacy-risks-and-business-compliance)).
- **Specific to face recognition.**
  - There is no face-recognition-specific law in India.
  - The Puttaswamy (2017) right-to-privacy tests (legality, proportionality, safeguards) frame the debate.
  - A Delhi High Court interim order (27 Nov 2026, *Dhananjay Bhole v. RBI*) stopped three NBFCs from using face-camera data beyond KYC or sharing it.
  - A July 2026 Supreme Court petition challenges Delhi Police's use of face recognition at protests ([Chambers](https://chambers.com/articles/facial-recognition-in-india-legal-framework-privacy-risks-and-business-compliance)).
- **Implication for us.** Our erase and expiry features match DPDP duties well. We still need:
  - a consent and notice flow (including for visitors, who are not the device owner),
  - handling for children's data,
  - a breach-notice process,
  - and a commercial-grade model licence.

---

## 6. Where we are behind

1. **Commercial model licence.** buffalo_l is non-commercial research only. We must either license it from InsightFace or switch to a model that allows commercial use ([InsightFace README](https://github.com/deepinsight/insightface)).
2. **Liveness / anti-spoofing.** This is table stakes for access control and attendance (Truein, FaceTagr, Mantra, eSSL, Hikvision, ZKTeco, AWS, Azure, HyperVerge). Without it, a printed photo could open a door.
3. **Phone app and push notifications.** Every consumer product and most enterprise ones alert a phone in real time (Tapo, Ring, Nest, Qubo, Truein, Staqu, Frigate).
4. **Web dashboard.** Competitors ship one for registering people, reviewing events and settings (Frigate, CompreFace, Staqu). Ours (December 2026) tries photos and videos, manages people and shows the history, and since then has a live view of the computer's camera with a name over every face and registering by clicking a face, but no live view of the cameras themselves, settings or separate user accounts.
5. **Live camera streams (RTSP/ONVIF/NVR).** Indian CCTV analytics players (Staqu, Videonetics, FaceTagr NBOX) and Frigate all work with cameras people already own. We require cameras that push photos.
6. **Measured accuracy and speed.** Competitors at least publish claims, and some have NIST participation. We have neither an accuracy number nor a server-grade latency number.
7. **Hardware / edge option.** Terminal vendors (Matrix, Mantra, eSSL, Hikvision, ZKTeco) sell a box that works offline at the door.
8. **Attendance and access-control workflows** (shifts, reports, door relay, card/PIN fallback) are standard in the Indian terminal market.
9. **Certifications** (ISO 27001, SOC 2) that enterprise buyers ask for. FaceTagr and HyperVerge advertise them.
10. **Night / IR performance.** Terminals advertise low-light and IR operation. Our accuracy in these conditions is untested.

## 7. Where we could be ahead

1. **Privacy-first and self-hosted by design.**
   - No cloud, per-camera tokens, encrypted backups, 30-day photo expiry and full erasure are built in.
   - Big cloud providers are gating or shrinking face services (Azure Limited Access; AWS streaming closed to new customers; Google offers no recognition).
   - Ring's cloud approach is drawing legal criticism.
   - These features map directly onto DPDP duties that start in May 2027.
2. **India doorbell gap.** We found no confirmed named-visitor face recognition doorbell officially sold in India (Ring not sold; Tapo D260 and Aqara G4 not confirmed in India; Qubo and CP Plus doorbells not confirmed). A privacy-respecting doorbell or entrance product for homes, housing societies and small offices looks under-served.
3. **Visit grouping and multi-face handling.** Grouping photos of one visit into one event, and recognising several people at once, are uncommon at the doorbell level. Terminals mostly handle one person at a time (Matrix FACE300 handles up to 4).
4. **Camera-agnostic, open API.** Unlike closed terminals and consumer ecosystems, any camera or integrator can push to us. That suits system integrators and housing-society apps.
5. **No per-call cloud fees.** Cloud APIs charge per image (for example AWS $0.001 per search, Luxand from $9/month), and SaaS charges per user (Truein ₹250–350/user/year + ₹49,000 base). For many cameras or frequent events, a fixed-cost self-hosted box can be cheaper (to be confirmed with our own cost model).
6. **Operations maturity.** Automatic restarts, backups, Prometheus/Alertmanager monitoring and rate limits are things open-source alternatives (CompreFace, Frigate) leave to the user.
7. **Transparent benchmarking.** If we publish reproducible numbers (model time per core, end-to-end p95, and miss rate at a stated false-alarm rate on doorbell-style images), we would be more honest than most vendors, whose claims cannot be checked.

---

## 8. Sources

NIST / independent
- NIST FRTE 1:1 – https://pages.nist.gov/frvt/html/frvt11.html
- NIST FRTE 1:N – https://pages.nist.gov/frvt/html/frvt1N.html
- NIST FRVT 1:1 API v6.0.1 (6 Oct 2026) – https://pages.nist.gov/frvt/api/FRVT_ongoing_11_api.pdf
- NIST FRVT report (Nov 2019, lists Videonetics) – https://www.nist.gov/system/files/documents/2019/11/20/frvt_report_2019_11_19_0.pdf
- Biometric Update, NIST FRTE 1:N results (16 Sep 2026) – https://www.biometricupdate.com/202609/new-nist-frte-1n-results-illustrate-facial-recognition-accuracys-multidimensionality
- Biometric Update, UIDAI SDK challenge (Jun 2026) – https://www.biometricupdate.com/202606/idbio-joins-neurotechnology-innovatrics-with-gold-in-uidai-biometrics-competition

Indian vendors
- Staqu – https://staqu.com/ ; https://www.tribuneindia.com/news/business/intin-announces-jarvis-by-staqu-an-ai-complement-to-convert-your-existing-cctvs-into-sales-revenue ; https://www.electronicsforu.com/india-corner/traditional-cctv-cameras-turning-into-intelligent-eyes ; https://www.businessinsider.in/staqu-launches-jarvis-an-artificial-intelligence-video-analytics-platform-for-india-prisons/articleshow/71955239.cms
- Videonetics – https://www.videonetics.ai/
- FaceTagr – https://www.facetagr.com/ ; https://www.biometricupdate.com/202306/india-using-face-biometrics-to-fight-fraud-in-voting-and-mobile-registration ; https://www.biometricupdate.com/202609/facetagr-offers-facial-recognition-to-id-missing-nepal-flood-victims
- Innefu – https://www.innefu.com/ ; https://thewire.in/rights/delhi-police-ai-facial-recognition
- Matrix Comsec – https://www.matrixcomsec.com/lp/argo-face300.html ; https://www.matrixcomsec.com/lp/face-recognition-attendance-system.html ; https://matrixcomsec.com/wp-content/uploads/2023/07/Matrix-COSEC-ARGO-FACEM-Technical-Specifications.pdf
- Mantra Softech – https://www.mantratec.com/Face-Recognition-Attendance-System-BioNIC-Xtreme-FX ; https://www.biometricupdate.com/202112/mantra-softech-joins-nist-facial-recognition-tests-for-verification-and-identification
- eSSL – https://www.esslsecurity.com/face ; https://m.indiamart.com/proddetail/essl-aiface-mars-access-control-system-2851728514797.html
- Truein – https://truein.com/pricing
- HyperVerge – https://hyperverge.co/ ; https://www.biometricupdate.com/202603/hyperverge-wins-indiaai-face-authentication-challenge ; https://www.biometricupdate.com/202202/hyperverge-impresses-in-nist-biometric-identification-paperless-travel-tests

Global providers
- AWS Rekognition – https://aws.amazon.com/rekognition/pricing/ ; https://docs.aws.amazon.com/rekognition/latest/dg/rekognition-availability-changes.html ; https://docs.aws.amazon.com/rekognition/latest/dg/considerations-public-safety-use-cases.html
- Azure Face – https://learn.microsoft.com/legal/cognitive-services/computer-vision/limited-access-identity ; https://azure.microsoft.com/en-us/pricing/details/cognitive-services/face-api/ ; https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/announcing-face-api-liveness-pricing/4066296 ; https://learn.microsoft.com/en-au/Azure/ai-services/face/whats-new-face
- Google Cloud Vision – https://docs.cloud.google.com/vision/docs/detecting-faces
- Face++ – https://www.faceplusplus.com/v2/pricing/
- Luxand – https://luxand.cloud/pricing
- Paravision – https://paravision.ai/product/face-recognition
- CompreFace – https://github.com/exadel-inc/CompreFace/releases ; https://www.sourceforge.net/projects/compreface/files/v1.2.0
- Frigate – https://docs.frigate.video/configuration/face_recognition ; https://idtechwire.com/frigate-0-16-adds-facial-and-license-plate-recognition-to-open-source-nvr/
- InsightFace – https://github.com/deepinsight/insightface

Consumer / terminals
- Qubo – https://apps.apple.com/in/app/qubo/id1438634467 ; https://www.businesstoday.in/technology/reviews/story/qubo-video-doorbell-pro-review-smart-security-that-fits-indian-homes-500478-2025-11-03
- CP Plus – https://www.reliancedigital.in/cp-plus-l-23-smartcam-wi-fi-doorbell/p/492796767 ; https://adityagroup.com/uploads/news/4a0c5b8c-46e3-4786-864a-aa4d0eaedba5.pdf
- EZVIZ – https://www.varindia.com/news/ezviz-introduces-cs-dl50fvs-plus-smart-video-door-lock-in-india
- Google Nest – https://support.google.com/googlenest/answer/9268625?hl=en ; https://support.google.com/googlenest/answer/9233159?hl=en ; https://blog.google/intl/en-in/products/hardware/google-nest-cam-battery-and-nest-aware-are-now-available-in-india/
- Ring – https://ring.com/blog/products-innovation/introducing-familiar-faces-a-new-way-to-see-whos-at-your-front-door ; https://www.eff.org/deeplinks/2025/11/legal-case-against-rings-face-recognition-feature ; https://community.ring.com/t/ring-skill-not-available-in-india/4220
- Tapo – https://tapo.com/us/blog/doorbell-cameras/doorbell-face-recognition ; https://www.t3.com/home-living/smart-home/tapos-new-4k-video-doorbell-looks-better-than-ever-and-theres-still-no-subscription-fees
- Aqara – https://macrumors.com/2023/03/23/aqara-video-doorbell-g4-homekit
- Hikvision – https://www.hikvision.com/en/products/Access-Control-Products/Face-Recognition-Terminals ; https://www.hikvision.com/en/newsroom/latest-news/2020/hikvision-announces-touch-free-minmoe-face-recognition-terminals ; https://www.pricebefore.com/hikvision-ds-k1t342mfwx-face-recognition-biometric-p1201507.html
- ZKTeco – https://www.zkteco.com/en/HybridBiometric4ZM/SpeedFace-V4L ; https://m.indiamart.com/proddetail/time-attendance-terminal-access-control-terminal-speedface-v5l-22657338773.html

Legal
- PIB, DPDP Rules notified (17 Nov 2025) – https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf
- Hogan Lovells – https://www.hoganlovells.com/en/publications/indias-digital-personal-data-protection-act-2023-brought-into-force-
- Chambers, FRT in India (1 Dec 2026) – https://chambers.com/articles/facial-recognition-in-india-legal-framework-privacy-risks-and-business-compliance
- Chambers, MeitY timeline proposal (2026) – https://chambers.com/articles/meity-plans-to-cut-short-dpdp-compliance-timeline-and-notify-cross-border-restrictions-for-sdfs
- India Briefing, Removal of Difficulties Order (Oct 2026) – https://www.india-briefing.com/news/dpdp-removal-of-difficulties-order-2026-consent-data-audit-47274.html/
- AZB & Partners, biometric data (Aug 2025) – https://www.azbpartners.com/bank/biometric-data-regulation-in-india-legal-landscape-and-risks/
- Bar & Bench, DPDP FAQ – https://www.barandbench.com/law-firms/view-point/digital-personal-data-protection-act-2023-faqs

### Caveats
- Hikvision pages and the Matrix speed page could not be read directly by our tools. Their figures come from search-result extracts of those official pages.
- No vendor's speed or accuracy claim was independently reproduced.
- Indian prices from marketplace listings (IndiaMART, Amazon trackers) vary widely and are not verified.
