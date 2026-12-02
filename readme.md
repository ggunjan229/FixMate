# FixMate - Cooperative Services Marketplace

**Local skills. Fair work. Shared prosperity.**

FixMate is an installable, mobile-first marketplace designed to help **labour cooperatives connect households and institutions with local cooperative workers**. It brings customer bookings, worker profiles, transparent matching, and cooperative administration into one application.

![](app/Fixmate.png)

## What makes FixMate different

- **Cooperative-first:** Designed to keep local work and workforce planning visible to labour cooperatives and their members.
- **Three role-based spaces:** Customers book services, workers manage their skills and jobs, and cooperative admins oversee verification and demand.
- **Explainable worker matching:** Eligible workers are ranked using distance, skills, availability, experience, certificates, ratings, and workload. The booking records the candidate count and match factors.
- **Demand-to-recruitment workflow:** Area forecasts are compared with the verified worker roster; staffing gaps create in-app admin alerts.
- **Built for different locations:** Bookings, worker profiles, and forecasts use coordinates, so the workflow is not restricted to Gurugram. Actual matching still depends on verified workers covering the requested area.
- **AI and voice help:** FixMate Helper can answer open-ended questions through an AI service; supported browsers can convert voice input to text.

## What FixMate does

- **Customers** browse services, create scheduled or urgent bookings, share a location, view worker assignment and nearby eligible-worker count, track booking status, leave a review, and view an invoice or demo payment record.
- **Workers** apply with skills, experience, certificates, rates, location, and travel radius; manage availability and assigned jobs. A cooperative admin must verify a new worker before they can receive bookings.
- **Cooperative admins** verify worker applications, oversee bookings, inspect service-area demand, and review recruitment alerts for staffing gaps.

The service is designed around labour cooperatives: it helps cooperatives make local worker supply, service demand, and assignment decisions visible to the people who organize the work.

## Data science and machine learning

- **Smart allocation:** The system first filters candidates by verification, availability, requested skill, schedule conflicts, and travel radius. It then ranks eligible candidates using a trained completion-probability score and transparent worker factors such as distance, experience, certificates, rating, and workload.
- **Demand forecasting:** A `HistGradientBoostingRegressor` is trained on a reproducible, synthetic three-year panel and evaluated with a chronological 90-day holdout. Outside the six demo Gurugram areas, the synthetic prior is a labelled cold-start estimate.
- **Bilingual assistant and voice input:** The interface supports **English and Hindi**. FixMate Helper sends questions to an external AI Pipe chat-completions service.

## Technology stack

 Python | Logistic Regression | Random Forest | XGBoost | Scikit-Learn | Render

## Architecture and workflow

```mermaid
flowchart LR
    C[Customer] --> PWA[FixMate installable app]
    W[Worker applicant] --> PWA
    A[Co-op admin] --> PWA
    PWA --> API[FastAPI API and role checks]
    API --> DB[(SQLite platform data)]

    API --> ELIG[Filter workers by verification, skill, availability, schedule, and travel radius]
    ELIG --> SCORE[Rank candidates using ML score plus explainable fairness factors]
    SCORE --> ASSIGN[Create booking and assign the best eligible worker]
    ASSIGN --> DB

    DB --> HIST[Area booking history and worker roster]
    HIST --> FORECAST[Service demand forecast]
    FORECAST --> GAP[Compare forecast staffing with eligible supply]
    GAP --> ALERT[In-app recruitment alert]
    ALERT --> A
    A -->|Review and verify applications| DB

    PWA -->|Question or voice-to-text| HELPER[FixMate Helper]
    HELPER --> AI[Configured AI service]
```

## Demo accounts

| Role | Email | Password |
|---|---|---|
| Customer | `customer@fixmate.local` | `customer123` |
| Verified worker — plumbing | `ravi@fixmate.local` | `worker123` |
| Verified worker — cleaning / caregiving | `meena@fixmate.local` | `worker123` |
| Verified worker — electrical | `amit@fixmate.local` | `worker123` |
| Cooperative admin | `admin@fixmate.local` | `FixMate!2026` |

These credentials are for local demonstrations only. Use private credentials and a strong token secret in any shared environment.

## Communication and documentation

- Booking status and recruitment-gap alerts appear in the app; the current prototype does not send SMS, email, or push notifications.
- The AI Helper uses `AIPIPE_API_KEY`; without it, the helper reports that the AI service is not configured. Voice input depends on browser support and permission.
- Read [the model card](docs/MODEL_CARD.md) for data, evaluation, and limitations, and [localization notes](docs/LOCALIZATION.md) for the current English/Hindi interface.

## Prototype boundaries

- Payment choices create demo ledger records; they do not move money or connect to a payment provider.
- Worker verification and welfare fields are cooperative records, not government identity checks or proof of insurance enrollment.
- Addresses are stored as text. Location matching uses coordinates shared by the customer and worker; no address-geocoding provider is connected.
- Forecast results outside areas with enough real booking history are cold-start estimates and should not be presented as locally validated demand.

## Verify

```powershell
python -m pytest -q
```
