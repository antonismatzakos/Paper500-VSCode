# Paper 500

This is a personal BTC/EUR spot paper simulation in Python 3.10+ using only the standard library. Explain changes in Greek. Keep edits small and consistent with the existing Python style.

- Start with `python -m unittest -v` (Windows launcher `py -3 -m unittest -v`). Re-run after edits.
- Preserve the original Kraken benchmark in paper.py, template.html, test_paper.py and the initial Paper500.html. The 23–29 Dec 2026 control week is excluded from the 90 days beginning 30 Dec 2026 UTC.
- Keep generated reports and changing state in local/. Use local_run.py for a working copy. Never replace the separate Library dashboard, automation or archive from this project.
- Proposed next experiment: implement Bitvavo public BTC-EUR 15-minute data in a separate module. Start with offline tests for sorted OHLC, UTC alignment, missing and unfinished intervals, duplicates and repeatability. Keep strategy, stake and evaluation dates comparable. Report all assumptions. Do not mix venue histories.
- Paper trading only. No account data, keys, private endpoints, funding or real orders. No secrets in tests, prompts, logs or commits.
