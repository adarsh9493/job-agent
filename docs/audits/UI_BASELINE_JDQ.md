# UI_BASELINE_JDQ.md

Headless Playwright inventory on port 8832 with a temp copy of data/ (no browser-profile), before any jd-quality change.

Steps: scan, skip. Console errors: 0. Page errors: 0.

### initial / sidebar
| Tag | Id or label | Visible |
|---|---|---|
| button | Search jobs | True |
| button | Jobs | True |
| button | Dashboard | True |
| button | modeButton | True |
| button | refresh | True |

### initial / search
| Tag | Id or label | Visible |
|---|---|---|
| button | scanNow | True |
| details | scanAdvanced | True |
| input |  | True |
| button | tailoringStart | True |
| details | nearMissSection | False |
| details | Scan details
      28/50 approved boards | True |
| button | Promote | True |

### initial / jobs
| Tag | Id or label | Visible |
|---|---|---|
| button | applySelected | False |
| button | manualSelected | False |
| button | applyStop | False |
| input |  | False |
| a | Resume | False |
| a | Cover letter | False |
| a | Job.md | False |
| a | Official posting | False |
| details | jobsDetails | False |

### initial / dashboard
| Tag | Id or label | Visible |
|---|---|---|
| a | Job link | False |

### after_scan / sidebar
| Tag | Id or label | Visible |
|---|---|---|
| button | Search jobs | True |
| button | Jobs | True |
| button | Dashboard | True |
| button | modeButton | True |
| button | refresh | True |

### after_scan / search
| Tag | Id or label | Visible |
|---|---|---|
| button | scanNow | True |
| details | scanAdvanced | True |
| input |  | True |
| button | Retry failed boards | True |
| button | tailoringStart | True |
| a | Official posting | True |
| button | Skip | True |
| details | nearMissSection | True |
| details | Scan details
      29/50 approved boards | True |
| button | Promote | True |

### after_scan / jobs
| Tag | Id or label | Visible |
|---|---|---|
| button | applySelected | False |
| button | manualSelected | False |
| button | applyStop | False |
| input |  | False |
| a | Resume | False |
| a | Cover letter | False |
| a | Job.md | False |
| a | Official posting | False |
| details | jobsDetails | False |

### after_scan / dashboard
| Tag | Id or label | Visible |
|---|---|---|
| a | Job link | False |

### jobs / sidebar
| Tag | Id or label | Visible |
|---|---|---|
| button | Search jobs | True |
| button | Jobs | True |
| button | Dashboard | True |
| button | modeButton | True |
| button | refresh | True |

### jobs / search
| Tag | Id or label | Visible |
|---|---|---|
| button | scanNow | False |
| details | scanAdvanced | False |
| input |  | False |
| button | Retry failed boards | False |
| button | tailoringStart | False |
| details | nearMissSection | False |
| a | Official posting | False |
| details | Scan details
      29/50 approved boards | False |
| button | Promote | False |

### jobs / jobs
| Tag | Id or label | Visible |
|---|---|---|
| button | applySelected | True |
| button | manualSelected | True |
| button | applyStop | False |
| input |  | True |
| a | Resume | True |
| a | Cover letter | True |
| a | Job.md | True |
| a | Official posting | True |
| details | jobsDetails | True |

### jobs / dashboard
| Tag | Id or label | Visible |
|---|---|---|
| a | Job link | False |

### dashboard / sidebar
| Tag | Id or label | Visible |
|---|---|---|
| button | Search jobs | True |
| button | Jobs | True |
| button | Dashboard | True |
| button | modeButton | True |
| button | refresh | True |

### dashboard / search
| Tag | Id or label | Visible |
|---|---|---|
| button | scanNow | False |
| details | scanAdvanced | False |
| input |  | False |
| button | Retry failed boards | False |
| button | tailoringStart | False |
| details | nearMissSection | False |
| a | Official posting | False |
| details | Scan details
      29/50 approved boards | False |
| button | Promote | False |

### dashboard / jobs
| Tag | Id or label | Visible |
|---|---|---|
| button | applySelected | False |
| button | manualSelected | False |
| button | applyStop | False |
| input |  | False |
| a | Resume | False |
| a | Cover letter | False |
| a | Job.md | False |
| a | Official posting | False |
| details | jobsDetails | False |

### dashboard / dashboard
| Tag | Id or label | Visible |
|---|---|---|
| a | Job link | True |

## Flows

- Session: {'mode': 'stopped', 'lock': 'free'} -> {'mode': 'running', 'lock': 'held:12236'}
- File links: [('Test_Candidate_Resume.pdf', 200), ('Test_Candidate_CoverLetter.pdf', 200), ('Job.md', 200), ('Test_Candidate_Resume.pdf', 200), ('Test_Candidate_CoverLetter.pdf', 200), ('Job.md', 200)]
