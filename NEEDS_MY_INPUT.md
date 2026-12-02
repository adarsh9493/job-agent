# Needs my input

## 1. Scout Motors application already submitted with a likely wrong answer

- Company: Scout Motors
- Job: Engineer, Whole Vehicle Test & Validation (5301121007)
- Question: “Do you currently work for Scout Motors?”
- Answer given: likely **Yes** (the pre-fix bank match returned Yes; the exact submitted payload is not stored).
- Correct stored answer: **No** — profile employers are Ford/Actalent, Danlaw, Pi-Square.
- Recommendation: **contact Scout Motors or withdraw/correct the application**. The job is already in the tracker as Agent applied (row 117), so it is out of the Ready/Jobs flow.

## 2. Citizenship claim audit

- Stored profile: **H-1B work visa, India citizen by birth, requires sponsorship**.
- Scout’s visible application form has no U.S.-citizen question; it asks legally authorized (Yes) and sponsorship (Yes).
- Torc has a citizenship checkbox group; the overnight dry run selected “Citizen or Legal Permanent Resident of a different country” and logged India. The U.S.-citizen box was unchecked. Torc was **not submitted**.
- If you saw a U.S.-citizen claim on another portal, send the company/page and I will audit that specific form before any further apply.

## 3. Torc submission

- Torc was submitted from the UI after the report was written (tracker row 118).
- Evidence: `data/applications/history/TorcRobotics_8945038002/confirmation_screenshot.png`, `answers_used.md`.
- `answers_used.md` shows non-US citizenship, India, authorized Yes, sponsorship Yes. Review the screenshot if you want to confirm.
- No further action is required unless you want that application reviewed/corrected.

## 4. Real OTP/security-code test

- The code wait/entry path is implemented and tested against a fake portal; a real post-submit code was **not** exercised because that requires submitting a real application.
- Recommendation: the first real submission should be watched; if no code arrives, the browser stays open and the job is parked.
