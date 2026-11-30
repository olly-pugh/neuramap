# Import-reduction baseline method (BL01 replica), version 1

| | |
|---|---|
| Method id | `import_reduction_baseline_method` |
| Version | 1 (`v1`) |
| Written | 2026-11-26. Olly (Fable 5.2, WP-LEDGER-04) |
| Roadmap | WP-LEDGER-04. Spec B6-04 |
| Replicates | Elexon Approved Baselining Methodology BL01, Baselining Methodology Document v3.0 [S1] |
| Reads | IC-14 telemetry series 1.0.0 (`src/gridq/contracts/telemetry_series.py`) |
| Implementation | `src/gridq/preregistered_baselines/bl01.py` |
| Status | Pre-registration document. Hashed and frozen (section 14) |
| Issuer | Neura, self-issued (ADR-D10, option b). Verifiers recompute; they do not approve |

This document fixes, before any demonstrator data exists, how Neura computes a P376 BL01
baseline for an import-reduction service from its own telemetry. It is a **replica**: the
baseline that settles a Balancing Mechanism or wholesale (P415) volume is the one SVAA computes
under the BSC. This replica lets Neura state, per Settlement Period, the baseline BL01 would give,
before SVAA's figure arrives and for entities SVAA never baselines (an asset meter inside a site,
spec B6-04, and the cooling method's dual report, `cooling_flex_baseline_method_v1.md` section 15).

**What existed when this was written.** No telemetry from any demonstrator site had been seen.
Every rule below was fixed without sight of the data it will judge.

**Labels.**

| Label | Meaning |
|---|---|
| [S1], [S2] | Taken from a source in section 3, read by the author on 2026-11-26. |
| [M] | A choice this document makes where the sources leave the point open. It claims no source. |
| [U] | Unconfirmed: the author could not check it against a readable source. |

## 1. Scope and claim

1. The replica computes, for one Baselined Entity and one Settlement Day `D`, the BL01 outputs
   [S1] section 3.3 requires: whether there was sufficient metered data, and a Baseline Value for
   every Settlement Period of `D`, split into Import and Export values ([S1] section 3.4.4).
2. Its only measured input is IC-14 telemetry. Its other inputs are declarations with no measured
   value in them: the Working Day calendar, the notified Event Days, and the Settlement Periods of
   `D` with an Acceptance or a Wholesale Market Activity Notification (section 5).
3. It never replaces a settlement figure. Where SVAA's Baseline Value is known, it governs and the
   difference is reported as a variance (spec B6-03).
4. It replicates BL01 only. It adds no cap, no weather term and no rule BL01 does not have.

## 2. Definitions and time base

| Term | Definition |
|---|---|
| Settlement Day | 00:00 to 24:00 hours on each day [S2], read on the `Europe/London` clock. It holds 48 Settlement Periods, or 46 or 50 on a clock-change day. |
| Settlement Period | A half-hour of a Settlement Day, numbered from 1 at local midnight. IC-14's `settlement_period_of` maps a UTC half-hour to its Settlement Day and number. |
| Clock-change day | A Settlement Day with 46 or 50 Settlement Periods (the start and end of British Summer Time). |
| Working Day | Has the meaning of Business Day [S2]: a day, other than a Saturday or a Sunday, on which banks are open in London for general interbank business in Sterling. |
| Non-Working Day | A Settlement Day that is not a Working Day [S1]. |
| Gate Closure | In relation to a Settlement Period, the spot time one hour before the spot time at the start of that Settlement Period [S2]. |
| Event Day | A Settlement Day the Lead Party has notified as affected by a circumstance of [S1] Appendix A: delivery of a Balancing Service, Virtual Trading, a site outage, equipment failure or site disconnection. |
| Baselined Entity Metered Volume | The net Import of the Baselined Entity in a Settlement Period, with net Export negative [S1] section 3.4.2(a). Written `M(d, p)` for day `d`, period `p`. |
| Unadjusted Baseline Value | `U(d, p)`, [S1] section 3.4.2. |
| In Day Adjustment | `A(D)`, [S1] section 3.4.3. |
| Baseline Value | `B(D, p)`, [S1] section 3.4.4. |

Arithmetic is exact. Every volume is a rational number of watt-hours and no figure is rounded
inside the method [M]. BL01 states volumes in MWh [S1] section 3.3; the conversion is a division
by 10^6 and changes no comparison.

## 3. Sources

| Ref | Source | Kind | What was read |
|---|---|---|---|
| S1 | Elexon, *Baselining Methodology Document*, Version 3.0, effective 7 November 2024, status LIVE. BSC Category 3 document. https://bscdocs.elexon.co.uk/category-3-documents/baselining-methodology-document | Primary | The on-page text of version 3.0, read on 2026-11-26 from the content embedded in the page: sections 1.1, 1.2, 2.2 (definitions), 3.1 to 3.3 (inputs, outputs, Table 1), 3.4 to 3.4.4 (Table 2, the clock-change mapping, the In Day Adjustment and the Import and Export split), 4, and Appendix A |
| S2 | BSC Section X, *Annex X-1: General Glossary*, version 115.0, as published as Appendix 4, "Legal Text for Elexon Ownership Change", to a UK Government consultation. https://assets.publishing.service.gov.uk/media/65afb532bc0de3000d187343/Appendix_4_-_Legal_Text_for_Elexon_Ownership_Change_-_Section_X-1_of_the_BSC.pdf (PDF SHA-256 `e72a7a5c60619b46011de93469170e08674a040c15314808750a97d0489b1d00` as downloaded on 2026-11-26) | Primary (BSC legal text, in a government-published copy) | The definitions of "Gate Closure", "Settlement Day", "Working Day" and "Business Day". The live Annex X-1 on bscdocs.elexon.co.uk loads by script and was not read; a later version may exist [U] |

Named but not read: BSC Sections S and S13, Annex S-2, BSCP602, BSCP503 and BSCP603. No rule here
is taken from them.

Two notes on [S1]. Its Table 2 says five to nine eligible Working Days are all used, while
section 3.4.2(b) says "six to 10". This method follows Table 2, which section 3.4.1 also points to
[M]. And [S1] states the two Step 4 formulas, `Max(Baseline Value, 0)` for the Import Metering
System and `– Min(Baseline Value, 0)` for the Export Metering System, in the page's markup rather
than its body text; they were read there.

## 4. The Baselined Entity and its metered volume

**4.1 Entity.** A Baselined Entity is a non-empty list of IC-14 series at one site, each with
quantity `active_power`, aspect `whole` and role `revenue_meter` or `operational_meter`. IC-14
records power in the load convention, positive into the site or asset, so a series is already a
net Import. The list is either the site boundary meter, which replicates an MSID Pair, or the
meters of one asset, which replicate an AMSID Pair [S1] section 3.1. Asset Differencing is not
replicated in version 1 [M].

**4.2 Curation.** Each series' raw `standard_1min` batches are curated by IC-14 `curate` to
`settlement_30min` with this registered curation method [M]:

| Field | Value |
|---|---|
| `method_id` | `ledger04-bl01-settlement-mean-v1` |
| `aggregation` | `mean` |
| `min_usable_ms` | `1800000` (every minute of the half-hour usable) |
| `usable` | `good` only |
| `applied_findings` | none |
| `rounding` | `half_even` (to the whole watt) |

A half-hour has a value only when all thirty one-minute samples are good and stamped on a
synchronised clock. Nothing is filled or estimated. A data-quality finding does not edit the
volume, as no finding edits a settlement meter's data; a sample a monitor doubts should be
flagged at source with a quality other than `good` [M].

**4.3 Volume.** For each Settlement Period, `M(d, p)` is the sum over the entity's series of the
curated mean power in watts, divided by 2, in watt-hours. `M(d, p)` exists only when every series
has a value for that half-hour [M].

## 5. Declared inputs

| Input | Holds | Rule |
|---|---|---|
| Working Day calendar | A first and last date it covers, the weekdays in that range on which banks in London are closed, and its source | A day the calendar does not cover is refused, not guessed [M]. Saturdays and Sundays are Non-Working Days by [S2] |
| Event Day notifications | Dates, each with one Appendix A reason [S1] | A notified date is not an Eligible Day |
| Dispatch declaration for `D` | The Settlement Periods of `D` with an Acceptance, and those with a Wholesale Market Activity Notification | Settlement Period numbers of `D` |

None of these holds a measured value.

## 6. Step 1: Eligible Days ([S1] section 3.4.1)

1. The window is the sixty Settlement Days `D − 60` to `D − 1`.
2. A day in the window is an Eligible Day when it is of the same type as `D` (Working or
   Non-Working), it has metered data, it is not a notified Event Day, and it is not a clock-change
   day.
3. **Has metered data** means `M(d, p)` exists for every Settlement Period of the day [M]. [S1]
   requires the Import and Export values to be "available" and does not say whether one missing
   half-hour makes a day unavailable; a day with a missing period cannot give a value for every
   period of `D`, so it is not used.
4. Selection, by Table 2:

| Day type of `D` | Eligible Days found | Days used |
|---|---|---|
| Working Day | 10 or more | The 10 most recent |
| Working Day | 5 to 9 | All of them |
| Working Day | fewer than 5 | None: insufficient data |
| Non-Working Day | 4 or more | The 4 most recent |
| Non-Working Day | fewer than 4 | None: insufficient data |

## 7. Step 2: Unadjusted Baseline Value ([S1] section 3.4.2)

1. **Working Day.** `U(D, p)` is the arithmetic mean of `M(d, h)` over the days used.
2. **Non-Working Day.** The four days used are ranked by their daily total, the sum of `M(d, h)`
   over the day. `U(D, p)` is the mean over the middle two. Where two totals are equal, the earlier
   date ranks lower [M]; [S1] does not say how a tie is broken.
3. **Corresponding period.** `h` is `p` on a 48-period day. When `D` has 50 periods: 1–2 → 1–2,
   3–4 → 1–2, 5–50 → 3–48. When `D` has 46 periods: 1–2 → 1–2, 3–46 → 5–48 [S1] section 3.4.2.
   Every day used has 48 periods, because a clock-change day is never eligible.
4. **Insufficient data.** `U(D, p)` does not exist, and `D` is reported as having insufficient
   data.

## 8. Step 3: In Day Adjustment ([S1] section 3.4.3)

1. **With an Acceptance.** Let `s` be the start of the first Settlement Period of `D` with an
   Acceptance. The In Day Reference Window is the three hours ending at Gate Closure for that
   period, `[s − 4 h, s − 1 h)`: six Settlement Periods, which may lie in `D − 1`.

   ```
   A(D) = sum over the six periods j of ( M(j) − U(j) ) / 6
   ```

   `U(j)` for a period of `D − 1` is that day's own Unadjusted Baseline Value, computed by this
   method for `D − 1`.
2. **Unavailable.** If any `M(j)` or `U(j)` of the window does not exist, `A(D) = 0` [S1]. In
   particular, when `D − 1` had insufficient data it has no Unadjusted Baseline Value, so a window
   reaching into it gives `A(D) = 0` [M]; [S1] gives "the first Settlement Day for which data was
   available" as the likely case of this rule.
3. **Later dispatches.** The same `A(D)` applies to every Settlement Period of `D`, so a second
   dispatch on `D` reuses it [S1].
4. **No Acceptance, a Wholesale Market Activity Notification.** `A(D) = 0` [S1] section 3.4.3.1.
5. **Neither.** The adjustment used is `A(D) = 0`. For assurance only, an adjustment is also
   reported for each period `p` of `D`, by item 1 with the window ending at Gate Closure for `p`
   [S1] section 3.4.3.1. It is never used in a Baseline Value.
6. **Replacement Reserve.** [S1] section 1.1 names Replacement Reserve Instructions beside Bid
   Offer Acceptances, but section 3.4.3 speaks only of Acceptances. The dispatch declaration
   lists the periods the declarer treats as having an Acceptance; this method does not decide
   whether a Replacement Reserve Instruction is one [U].

## 9. Step 4: Baseline Value ([S1] section 3.4.4)

1. With sufficient data, `B(D, p) = U(D, p) + A(D)`.
2. With insufficient data, `B(D, p) = M(D, p)`, the out-turn metered volume, so no volume is
   delivered [S1] section 3.4. If `M(D, p)` does not exist, `B(D, p)` does not exist and is
   reported as missing, never as zero [M].
3. Import Baseline Value `= max(B, 0)`; Export Baseline Value `= − min(B, 0)`.

## 10. Records

Every result is canonical JSON, hashed with SHA-256 as `gridq.contracts` hashes its payloads,
and carries: this method's pre-registration hash; the content hash of the IC-4 registration
object it ran under; the content hash of every curated IC-14 record it read; the hashes of the
calendar, the Event Day notifications and the dispatch declaration; the Eligible Days and the
days used; `U`, `A`, `B`, Import and Export per period; the assurance adjustments where item 8.5
applies; and the pre-registration verdict of section 13. A verifier holding these records and the
raw IC-14 batches recomputes every figure exactly. Results are labelled "self-issued by Neura".

## 11. Where the replica and SVAA can differ

1. **Data source.** SVAA reads Half Hourly Data Aggregator or Data Collector volumes [S1]
   section 3.1. The replica reads the site's IC-14 telemetry. A revenue meter's half-hour energy and
   the mean of its one-minute power readings can differ by meter resolution and timing.
2. **Settlement runs.** SVAA may default to an earlier Settlement Run's data [S1] section 3.4.1. The
   replica reads one curated revision.
3. **Missing data.** Section 6.3 is stricter than SVAA may be.
4. **Event Days.** The replica uses the notifications it is given. BSCP602 governs what SVAA
   accepts and was not read [U].

Each difference shows as a variance against SVAA's figure. None is corrected by the replica.

## 12. Parameter register

| Parameter | Value | Basis |
|---|---|---|
| History window | `D − 60` to `D − 1` | [S1] 3.4.1 |
| Working Day selection | 10 most recent; 5–9 all; fewer than 5 insufficient | [S1] Table 2 |
| Non-Working Day selection | 4 most recent, middle 2 by daily total; fewer than 4 insufficient | [S1] Table 2, 3.4.2 |
| Tie in daily total | Earlier date ranks lower | [M] |
| In Day Reference Window | Six periods ending at Gate Closure, one hour before the first period with an Acceptance | [S1] 3.4.3, [S2] |
| Metered data on a day | Every period has a value | [M] |
| Curation | Section 4.2 | [M] |
| Calendar outside its coverage | Refused | [M] |

## 13. Pre-registration verdict

A result states whether its inputs postdate the registration. The registration record states a
time no later than which it existed. When every live IC-14 batch the result read starts at or
after that time, the result is **pre-registered**. When any starts before it, the result is **not
pre-registered**, and says so; it is still computed, so the record is complete. A result computed
only from synthetic fixtures says **synthetic**, and is never evidence.

## 14. Version and change control

1. **Identity.** This file is `import_reduction_baseline_method` version 1. Its identity is its
   pre-registration hash, defined in section 14.1.
2. **Frozen once hashed.** After the tag `methods/import-reduction-baseline-v1`, no byte of this
   file changes. A change is a new file, `import_reduction_baseline_method_v2.md`, with a new hash,
   a new tag and its own registration.
3. **A result stays under its version.** A figure computed under v1 is never recomputed under a
   later version and presented as the same figure.
4. **If [S1] changes.** A new version of the Baselining Methodology Document is followed by a new
   version of this method, registered before it is used. v1 figures stay v1 figures.
5. **Registration.** The record is an IC-4 evidence object of type `baseline_method` with issuer
   role `neura_self_issued` (ADR-D10), unverified, whose `document_hash` is `sha256:` followed by
   the hash of section 14.1. WP-LEDGER-04 registers it.
6. **Withdrawal.** v1 is withdrawn, if found unsound, by an appended record giving the reason.
   Its figures stay on the record, marked as produced under a withdrawn method.

### 14.1 Pre-registration hash

**Rule.** The pre-registration hash is the SHA-256, in lower-case hexadecimal, of this file's
exact bytes with the one line that begins `Pre-registration hash:` removed, together with that
line's terminating newline. It is the rule of `cooling_flex_baseline_method_v1.md` section 20.1.

**To recompute it** (any POSIX shell, from the repository root):

```
grep -v '^Pre-registration hash:' docs/methods/import_reduction_baseline_method_v1.md | shasum -a 256
```

No other line of this file begins with that text. The file is UTF-8 with LF line endings and ends
with a newline.

Pre-registration hash: sha256:b16346c9f47aa5c795915f994a199c11e3911937dd293fe3b7e5c5f279f0e9a2
