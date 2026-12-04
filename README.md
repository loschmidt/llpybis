# llpybis

An openBIS V3 Python client whose core is **generated from the openBIS Java DTOs**, with a
pybis-compatible layer on top so existing code keeps working as a drop-in.

```python
o = Openbis(url); o.login(user, pw)

o.get_samples(type="PROCESS")            # legacy pybis surface

c = SampleSearchCriteria(); c.withCode().thatEquals("S1")
fo = SampleFetchOptions(); fo.withType(); fo.withRegistrator()
res = o.v3.searchSamples(c, fo)          # generated API, mirrors the Java client
res.getObjects()[0].getRegistrator()
```

## Not implemented yet

Every public method of pybis's `Openbis`, entity, type, `Things` and AFS classes exists here, as
of the commit named under [Attribution](#attribution); `tests/test_compat_pybis_surface.py` fails
if one goes missing. Outside that:

- **Not ported:** ELN spreadsheets (`Spreadsheet`; `new_spreadsheet` raises), imaging
  (`pybis/imaging.py`, `ImagingControl`), the RO-Crate client (`pybis/ro_crate`), and the
  `pybis.search` predicates (`Cmp`, `All`, `Any`, `Not`, `IsSet`).
- **Raise `NotImplementedError` by design:** SSHFS mounting (`mount`, `get_mountpoint`, …,
  `DataSet.symlink`/`is_symlink`/`is_physical`), downloading LINK data sets,
  `save_token_on_behalf`, `decode_attribute`, and `DataSet.upload_files_v1` (pybis's V1
  dataset-uploader path; `save()` and `upload_files_v3` use the V3 upload).

`Experiment.del_samples` and `move_property_to_top`/`move_property_after` raise too: pybis
declares them but never implemented them.

## Why not patch pybis

openBIS serializes a repeated object once, tagging it `"@id": N`; every later occurrence is the
bare integer `N`. Reversing that safely needs **type information** — an integer is a
back-reference only where the field's declared Java type is a DTO.

pybis instead guesses from a hardcoded field-name allowlist (`pybis/utils.py:59-90`), which fails
two ways: a field not on the list keeps a raw integer, and on a cache miss
`graph[key] = found.get(value)` overwrites the reference with `None`. Both are reproduced in
`tests/test_serialization.py`, which passes here and fails against upstream pybis.

The naive fix — dereference every integer — is worse: it corrupts genuine numbers such as a
`Date` or a user property value. That is *why* the allowlist exists. The rule needs no list at all:

> dereference an integer iff the field's declared type is an openBIS DTO

`dict[str, Any]` (user property values) is excluded automatically, and so are enums: an enum is a
`@JsonObject` in Java but travels as a bare string and is never an `@id` target.

The type information is **derived from the generated classes' own annotations** (`typeinfo.py`),
not from a parallel table — every field has a getter annotated with its real type, so `dto.py` is
the single source of truth. Derivation is cached per class and costs ~20 ms if every type is
touched, usually far less.

## The V3 namespace

`llpybis.v3` is the typed API: every generated DTO, plus the facade types behind `o.v3`.

```python
from llpybis import Openbis, v3

o = Openbis("https://openbis.example.org")
o.login(user, password)

criteria = v3.SampleSearchCriteria()
criteria.withType().withCode().thatEquals("PROCESS")

fetch = v3.SampleFetchOptions()
fetch.withProperties()
fetch.withParents()

result = o.v3.searchSamples(criteria, fetch)
```

`v3.dto` is the same set under an explicit name (`from llpybis.v3 import dto`), and
`v3.ApplicationServerApi` / `v3.DataStoreServerApi` are the types of `o.v3` and `o.dss`, for
annotating a function that takes one.

Import `_generated` directly only if you are working on the generator — `v3` is the stable path.

## Fluent builders

Two different Java behaviours share the `with*` spelling, and conflating them produces requests
the server silently ignores (an unfiltered search, or fetch options that fetch nothing):

- a **fetch option** assigns a real field — `SampleFetchOptions.withType()` sets `type`;
- a **search criterion** appends to the inherited `criteria` list — `withCode()` is
  `with(new CodeSearchCriteria())`.

A terminal `that*` returns `void` in Java and sets `fieldValue` to a typed value object
(`thatEquals("x")` → `StringEqualToValue`). That mapping exists only inside Java method bodies, so
it is parsed from the `*FieldSearchCriteria` sources at generation time rather than hardcoded.

```python
c = SampleSearchCriteria(); c.withCode().thatEquals("HIER_1")
```
```json
{"@type": "as.dto.sample.search.SampleSearchCriteria", "criteria": [
  {"@type": "as.dto.common.search.CodeSearchCriteria",
   "fieldValue": {"@type": "as.dto.common.search.StringEqualToValue", "value": "HIER_1"}}]}
```

## Layout

```
generator/src/main/java/…/llpybis/   Main, Reflector, BodyAnalyzer, Emitter, Naming
src/llpybis/_generated/              dto.py, types.py, facade.py   (committed; do not edit)
src/llpybis/_generated/              unknown-bodies.txt            (see below)
src/llpybis/v3.py                    public V3 namespace: every DTO + the facade types
src/llpybis/typeinfo.py              per-field wire info, derived from dto.py's annotations
src/llpybis/                         dto_base.py, serialization.py
tests/
```

## Behaviour is ported, not guessed

Reflection gives signatures but not behaviour. Inferring behaviour from a method's *name* is what
produced a run of wrong emissions — an operator method treated as a criterion factory, a property
builder that dropped the code it applies to, a missing `fieldType`. So `BodyAnalyzer` reads the
Java bodies and classifies what each method actually does, and the emitter emits from that.

Of the 3541 public methods with bodies, 79% are a bare return or assign; the rest are a handful of
shapes (lazy init, guarded getter, has-check, `that*`→value, `with*`→criterion, multi-field setter,
delegation). **163 are not recognised** — genuinely bespoke methods such as the typed property
accessors and `Spreadsheet` cells, which the compat layer implements by hand. Those are emitted as
stubs that raise `NotImplementedError` naming the Java source, so a missing port is never a bare
`AttributeError`.

`_generated/unknown-bodies.txt` is that exact set, written by the generator and committed. A method
dropping off the list just rewrites it; a **new** one fails the build and is named, so an openBIS
upgrade that introduces an unfamiliar shape cannot pass unnoticed — and the diff shows what changed.

988 DTOs, 157 AS + 8 DSS facade methods.

## Regenerating

Only needed when openBIS itself is upgraded. The generated files are committed so day-to-day work
and CI need no JVM.

```bash
JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64 ./gradlew :llpybis:generate
```

Gradle 8.14 cannot read Java 25 class files, and the machine default is 25 — hence the explicit
`JAVA_HOME`. Output is byte-stable: regenerating twice must leave an empty `git diff`.

Two constraints are worth knowing before touching the generator:

- The published API jar is compiled **without `-parameters`**, so reflecting on it yields
  `arg0`, `arg1`, …. The build recompiles the two API interfaces from the linked sources with
  `-parameters` and places them ahead of the jar.
- The reflecting classloader uses the **platform** loader as its parent. The jar is also on the
  generator's own classpath, and parent-first delegation would otherwise shadow those
  `-parameters` classes.

## Autocomplete

`openbis.get_<TAB>` offers every getter, and `things[0].` knows which entity it holds.

Two things make that work, and both are easy to break:

- **`src/llpybis/py.typed`** — without this marker a type checker ignores the package's
  annotations entirely once it is installed.
- **`compat/facade.pyi`** — the regular getters are attached with `setattr` at import time, which
  no IDE or checker can see. The stub declares the whole surface and is produced by **mypy's own
  `stubgen --inspect-mode`**, which imports the module and reads the live class, so it picks those
  getters up like any other method. `_stubgen.py` is a thin wrapper around it. Regenerate with
  `python -m llpybis.compat._stubgen`; a test fails if the checked-in file is stale.

  The element type of a returned `Things` comes from the annotation in `facade.py`
  (`-> Things[Sample]`) and stubgen copies it through, so that stays declared in one place.

`Things` is generic in its element type, so `get_samples()` is a `Things[Sample]` and indexing,
slicing and iteration all keep that type.

## pybis compatibility

The methods that are deliberately not provided (see [Not implemented yet](#not-implemented-yet))
raise `NotImplementedError` naming the reason and the alternative, rather than being absent.
`get_server_information()` returns pybis's `ServerInformation` (`info.api_version`,
`is_version_greater_than`), which is still the dict of the server's answer.

The session token can be cached, as in pybis: `login(save_token=True)` writes
`~/.pybis/<hostname>.token` at mode `0600`, `Openbis()` adopts it on construction, and `logout()`
removes it. `save_token_on_behalf` is not ported — it parses a username out of the token, resolves
it with `pwd.getpwnam` and `chown`s the file, which is JupyterHub-specific privileged behaviour.

Two behaviours differ from pybis on purpose:

- **`new_transaction()` is atomic.** pybis batches one request per entity type with no atomicity
  across types; here the same `add()`/`commit()` API runs inside a real two-phase commit, so a
  failure rolls the whole set back instead of leaving part of it applied.
- **Property codes are case-insensitive.** pybis accepts `p["DISPLAY_NAME"] = x` and then returns
  `None` for `p["DISPLAY_NAME"]`; both spellings work here.

## Files: the AFS client

`o.afs` is the file store, created on first use:

```python
o = Openbis(url, afs_url="https://host/afs-server")
o.afs.write(sample.permId, "data.csv", content)
o.afs.read(sample.permId, "data.csv")
o.afs.list(sample.permId, "/")
```

Adapted from pybis (`pybis/afs/afs_client.py`, Apache-2.0; see [Attribution](#attribution)), with
the wire protocol unchanged —
GET for metadata, POST with a binary chunk codec for read/write, DELETE for delete; the server
rejects any other verb. Two differences:

- **Transactions work.** pybis has `interactiveSessionKey` and `transactionManagerKey` commented
  out in all thirteen of its request builders, so its AFS client cannot join a two-phase commit.
  Here a call made inside a transaction carries both, which is how the AFS server joins the commit
  the AS coordinates; outside one it goes straight to AFS.
- An omitted `read` limit resolves from the file's listed size. The server rejects a limit longer
  than what remains, so defaulting to the chunk maximum fails on every short file.

## Files: the legacy DSS

A data set kept on the DSS is read through pybis's `DataSet` methods:

```python
ds = o.get_dataset("20260101-1")
ds.file_list                          # paths, directories excluded
ds.get_files("/original")             # DataFrame (pandas)
ds.download(destination="out")        # -> out/<permId>/original/...
ds.request_archiving()                # also archive(), unarchive(), revoke_*/request_unarchiving()
```

`get_dataset_files`, `get_file_list` (the V1 listing, rebuilt from `searchFiles`), `file_links` and
`rel_file_links` are there too. All of it is adapted from pybis (see [Attribution](#attribution)).
Things that work differently from pybis:

- **One host.** DSS calls, uploads and downloads all go to `dss_url=` if given, else the AS host.
  The fast-download servlet URL the DSS reports is built from its `download-url` setting, which
  under docker is often an internal address, so only its path is kept.
- **Downloads always use fast download** (`compat/fast_download.py`, protocol v2). pybis's
  per-file download for servers older than 3.5 is not ported; `workers` is accepted and ignored.
- **AFS data sets raise**, pointing at `o.afs`, instead of listing nothing. LINK data set downloads
  (the external file service) and `symlink`/`is_symlink`/`is_physical` (an SSHFS mount) raise
  `NotImplementedError`.

## Attribution

Parts of llpybis are adapted from **pybis**, part of the openBIS repository
<https://sissource.ethz.ch/sispub/openbis> at commit `f9a29a8fcf72b93c127aa6d04357fe260b0b1763`,
Copyright ETH Zürich, Scientific IT Services, licensed under the
[Apache License, Version 2.0](http://www.apache.org/licenses/LICENSE-2.0). Each file below names
its source and what was changed:

| llpybis | adapted from (`api-openbis-python3-pybis/src/python/pybis/`) |
|---|---|
| `afs/client.py` | `afs/afs_client.py` |
| `afs/chunk.py` | `afs/chunk.py` |
| `compat/fast_download.py` | `fast_download.py` |
| `compat/uploads.py` | `dataset.py` (`DataSet.upload_files_v3`) |
| `compat/entities.py`: entity navigation and convenience methods | `space.py`, `project.py`, `experiment.py`, `sample.py`, `dataset.py` |
| `compat/entities.py`: `DataSet` DSS files and archiving | `dataset.py` (`DataSet`) |
| `compat/entity_types.py`: sequence/code, validation plugin, semantic annotations | `entity_type.py` |
| `compat/simple_entities.py`: roles, PAT renewal, type-group assignments, term ordering | `person.py`, `group.py`, `pybis.py`, `type_group.py`, `vocabulary.py` |
| `compat/attributes.py`: `tags`, `get_container`, `download_attachments` | `attribute.py` |
| `compat/things.py`: `get_parents`/`get_children`/`get_samples`/`get_datasets` | `things.py` |
| `compat/server_information.py` | `pybis.py` (`ServerInformation`), `attachment.py` |

## Tests and type checking

```bash
PYTHONPATH=src pytest tests
mypy                      # strict; config in pyproject.toml
```

The generated modules are type-checked too — a typing error there is a *generator* bug, so the fix
is to change the emitter and regenerate, never to edit `_generated/`.

Two rules the emitter follows, both learned from `mypy --strict`:

- **Class names in hints are never quoted.** Every generated module starts with
  `from __future__ import annotations`, so annotations are already lazy. Quoting would produce
  `"Person" | None`, which is not a valid union — it breaks type checkers *and*
  `typing.get_type_hints()` at runtime. It also needs no version cap: unquoted forward references
  under the future import work on any supported Python.
- **Java generics are declared and parameterized.** `SearchResult<OBJECT>` becomes
  `class SearchResult(DtoBase, Generic[_T0])`, and a bare use in a hint or base-class list is
  filled with `Any`. The element type is carried by the wire `@type`, not by the annotation.
