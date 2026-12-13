# UI_BASELINE_BUGFIX.md

Headless Playwright inventory on port 8833 with a temp copy of data/ (no browser-profile),
before the part 6 bug-fix pass.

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
| button | tailoringStart | True |
| details | nearMissSection | False |
| details | Scan details
      No scan has run yet. | True |

### initial / jobs
| Tag | Id or label | Visible |
|---|---|---|
| button | applySelected | False |
| button | manualSelected | False |
| button | applyStop | False |
| details | jobsDetails | False |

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
| details | nearMissSection | False |
| details | Scan details
      28/50 approved boards | True |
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
| a | Official posting | False |
| button | Skip | False |
| details | nearMissSection | False |
| details | Scan details
      28/50 approved boards | False |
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
| a | Official posting | False |
| button | Skip | False |
| details | nearMissSection | False |
| details | Scan details
      28/50 approved boards | False |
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

- Session: {'mode': 'stopped', 'lock': 'free'} -> {'mode': 'running', 'lock': 'held:5944'}
- File links: [('Test_Candidate_Resume.pdf', 200), ('Test_Candidate_CoverLetter.pdf', 200), ('Job.md', 200), ('Test_Candidate_Resume.pdf', 200), ('Test_Candidate_CoverLetter.pdf', 200), ('Job.md', 200)]
- Metrics: {'ok': True, 'prepared': 2, 'ready': 2, 'applied': 85, 'agent_applied': 2, 'manual_applied': 5, 'unattributed_applied': 78, 'active': 55, 'interviews': 2, 'offers': 0, 'skipped': 27, 'raw_total': 117, 'valid_records': 114, 'excluded_note_rows': 3}
