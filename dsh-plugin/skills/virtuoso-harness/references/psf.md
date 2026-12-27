# PSF measurements

## Choose what to save

Use the analysis instance names and explicit save statements from the deck. For example, these are **fragments** for an existing Spectre circuit with the named nets and devices. Use the relevant lines and actual hierarchical instance paths.

```text
save out in
save M1:oppoint M2:oppoint
dcOp dc
tran tran stop=1u
acOp ac start=1 stop=1G dec=20
```

Make sure the required model sections, stimuli and results are present. A DC node voltage alone does not establish a transistor operating region. For device OP data, save the requested devices' operating points or generate an operating-point info analysis.

Use `--analysis` with the exact result filename when there are several analyses. The name depends on the deck and engine. For example `dcOp dc` can produce `dcOp.dc`, `acOp ac` can produce `acOp.ac`, and a separate OP info analysis can produce `dcOpInfo.info`. Each call to `read` selects one result file. An ambiguous match fails.

## Discover files and saved fields

If the names are known, go straight to the measurement. Otherwise start with the same successful run ID.

```sh
vh sim list ID
vh sim list ID --analysis dcOp.dc --match 'M1:*' --limit 12
vh sim list ID --analysis dcOp.dc --match 'M1:*' --limit 12 --offset 12
vh sim list ID --analysis dcOpInfo.info --match 'DUT.M1:*'
vh sim list ID --analysis acOp.ac --match 'v*'
```

- Without `--analysis`, use `items[].name` as a job-relative path, e.g. `raw/acOp.ac`. A unique basename also works.
- With `--analysis`, inspect field names, types, available units and `axis` metadata. A single DC point has a null axis. Use the exact saved instance path to check which fields exist on that device. Quoted globs are case-sensitive.
- `matched` is the total after filtering. The first page holds up to 20 names by default. Set `--limit` to 1–100 and pass `next_offset` to `--offset` for the next page. A null offset ends the list. Narrow the pattern instead of printing all pages. Listing returns no sample values.

## Device operating points

```sh
vh sim op ID --analysis dcOp.dc --limit 8
vh sim op ID --analysis dcOp.dc --fields region,gm,gds,vds,vdsat --limit 50
vh sim op ID --analysis dcOp.dc --where 'inst=="M1" || inst=="M2"' --fields region,gm
vh sim op ID --analysis dcOp.dc --where 'region!=2' --fields region,vds,vdsat
```

- Read `data.analysis`, `data.matched` and `data.rows`. The first command shows instance names only. Without `--fields`, rows contain `inst` plus fields referenced by the predicate. Field names are exact and model-dependent. An unknown field can fail the entire request.
- Predicates support field names, quoted strings, numbers, comparisons (`== != < <= > >=`), parentheses and `&& || !`. Use numeric base units such as `1e-6`. Use `vh sim eval` for arithmetic and design-specific checks.
- `matched` counts all matches before `--limit` (default 50, range 1–1000). A device missing a predicate field can be skipped. A projected field may be absent on some devices. A zero-row violation query alone cannot prove that all required devices passed.
- For sign-off, check the expected instance names and required fields for **each** operating point. Confirm the PDK's region encoding before using `region!=2`. Check voltage and current sign conventions for each terminal and device type.

If a device is missing, check the exact hierarchy, the OP save statements and the selected file. If a field is unknown, retry the same ID with a small set of confirmed fields. Compare the returned names against the device list from the deck. The simulation loop example includes a `checked_op` helper for this check. Inspect the returned columns locally and print only the exceptions during a sweep.

## Scalars, transients, AC and stability

```sh
vh sim query ID 'out,vdd:p' --analysis dcOp.dc
vh sim query ID 'clk,pp(out),rms(out),period(clk)' --analysis tran.tran
vh sim query ID 'first(out),last(out),max(out)' --analysis acOp.ac
vh sim query ID 'phaseMargin,phaseMarginFreq' --analysis stbAna.margin.stb
```

Read `data.analysis` and `data.values`. Keys in `values` are the requested names or metric strings, for example `values["pp(out)"]`. Use the exact signal spelling, case and hierarchy. Quote the comma-separated argument in the shell.

| Expression | Meaning |
| --- | --- |
| A scalar name | The saved scalar. A complex scalar has `real` and `imag`. Use the exact STB margin filename and keys produced by the simulator. |
| A waveform name | Sample statistics including `n`, `min`, `max`, `mean`, `rms`, `first` and `last`. No sample array is returned. |
| `min(x)`, `max(x)`, `mean(x)`, `rms(x)`, `first(x)`, `last(x)`, `pp(x)` | One statistic. Mean and RMS weight samples equally. `pp` is max minus min. |
| `period(x)`, `freq(x)` | Time sweeps only. Uses the median spacing between rising mid-swing crossings. Requires at least two crossings. |

The positional expression above and waveform plots use magnitudes for complex vectors. In this mode `first(out)` is the first sampled magnitude. A low-frequency sample alone does not establish the DC limit. `freq(out)` measures transient frequency.

## Python in the job directory

Use `vh sim eval` for custom measurements on a **successful** run. Give either a Python expression or a script that assigns `result`. The client reads `--file` as UTF-8. A fresh Python process runs the source in the job directory on the daemon host. Imports use that host's Python environment. The default timeout is 30 seconds.

```sh
vh sim eval ID 'files()'
vh sim eval ID 'signals("dcOp.dc", "M1:gm*")'
vh sim eval ID 'op()["M1"]["gm"]'
vh sim eval ID --file ac.py --timeout 30
```

| Helper | Return value |
| --- | --- |
| `files()` | Sorted job-relative PSF file names. |
| `signals(analysis, match="*")` | Sorted saved signal names matching a case-sensitive glob. Use `vh sim list` for paged results and axis metadata. |
| `read(analysis, *names)` | A mapping keyed by exact names. Specify one or more signals. A swept result includes its axis first, e.g. `freq` or `time`. Vectors are Python sequences. Complex samples retain phase. Single-point values are scalars. For packed OP structures the decoder reads the selected device records and exposes only the requested fields. |
| `op(analysis=None)` | Full operating-point map keyed by instance and field. Omit the name for automatic OP file selection. Specify the file when ambiguous. |

Only run trusted Python. It has the daemon account's file and process access, including outside Scratch. Timeouts cannot undo writes. Script stdout and stderr are discarded. Return a short JSON value in `data`, at most 65,536 UTF-8 bytes. Reduce waveforms on the host. Direct trace objects, complex values, NaN and infinities cannot be returned. Convert complex measurements to real quantities and library scalar types to Python numbers. Never convert traces to lists or strings for transfer.

### AC gain, phase and a falling unity crossing

Save as `ac.py`. Adapt the filenames and names to the saved sweep. Form the differential input from phasors before taking magnitude. This example interpolates dB against log frequency and phase along the shorter arc between adjacent samples. An exact zero counts only when followed by a negative value. A touch or missing crossing leaves `falling_0dB` null.

```python
from math import degrees, log10
from cmath import phase

d = read("acOp.ac", "out", "vip", "vin")
f = d["freq"]
h = [o / (p - n) for o, p, n in zip(d["out"], d["vip"], d["vin"], strict=True)]
db = [20 * log10(abs(z)) for z in h]
if f[0] <= 0 or any(b <= a for a, b in zip(f, f[1:])):
    raise ValueError("Expected increasing positive frequencies")

result = {"first_Hz": f[0], "first_dB": db[0], "falling_0dB": None}
for i, left in enumerate(db[:-1]):
    if left <= 0:
        continue
    j = i + 1
    while j < len(db) and db[j] == 0:
        j += 1
    if j == len(db) or db[j] > 0:
        continue
    k = i + 1
    t = left / (left - db[k])
    hz = f[i] * (f[k] / f[i]) ** t
    angle = phase(h[i]) + t * phase(h[k] / h[i])
    result["falling_0dB"] = {"Hz": hz, "phase_deg": degrees(angle),
                             "bracket_Hz": [f[i], f[k]]}
    break
```

Check the bracket and sampling density. Increase resolution if phase changes by 180° or more per step. `first_dB` is sampled at `first_Hz`. The reported phase uses the local branch at the crossing. Use the appropriate feedback sign and unwrapped loop phase for phase margin, or query the corresponding STB margin directly. Keep the run ID and testbench conditions with every result.

### Combined operating-point checks

Save as `op.py` and run `vh sim eval ID --file op.py`. Replace the expected device names, region code and sign conventions for your PDK. Direct indexing makes an absent device or field fail explicitly. This example checks headroom and flags undefined gm/Id without transferring the OP map.

```python
devices = op("dcOp.dc")
core = [f"M{i}" for i in range(1, 10)]
result = {}
for name in core:
    row = devices[name]
    headroom = abs(row["vds"]) - abs(row["vdsat"])
    gm_id = abs(row["gm"] / row["id"]) if row["id"] else None
    if row["region"] != 2 or headroom <= 0 or gm_id is None:
        result[name] = {"region": row["region"], "headroom_V": headroom,
                        "gm_over_id": gm_id}
result = {"checked": len(core), "exceptions": result}
```

For hierarchical names, use e.g. `op("dcOpInfo.info")["DUT.M1"]`. On a selection error, check `Nearby`, inspect `vh sim list ID --analysis FILE`, then retry the same run. A script may combine multiple result files in that job.
