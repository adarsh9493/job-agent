# CAPTCHA

- **Never bypass a CAPTCHA.** No solver services, token injection, or hidden-response tricks.
- **Visible** challenge (checkbox, image grid, slider, "verify you are human"): pause and ask the user to solve it in the open browser, then resume the normal reviewed flow from the same field. Do not resubmit or skip review because the page was idle.
- **Hidden** score-based challenge (e.g. reCAPTCHA v3 `textarea[name="g-recaptcha-response"]`) with no visible prompt is normal — continue.
- If a visible challenge blocks the portal **and** an Easy Apply exists for the **same** role, ask and wait for user approval before using a job board (`AGENTS.md` rule 1). Never switch boards without it.
- Record `Manual Application Submission Needed` through the `data` sub-agent with the reason and exact step reached, then continue to the next role. Deliberate manual choice is a separate status: `Ready for manual submission`.
