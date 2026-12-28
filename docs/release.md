# Releasing

A release is a version tag (`vX.Y.Z`) on `main`. Pushing the tag starts the release workflow,
`.github/workflows/release.yml`, which builds the package and uploads it to TestPyPI
and then to PyPI with trusted publishing (OIDC): there is no PyPI token in the repository or in the
GitHub settings ([ADR-39](decisions.md#adr-39-releases-are-published-to-pypi-from-a-tag)). The
workflow runs no tests: the git hooks ran them before the tag was pushed.

The `build` job runs on a self-hosted runner. The two upload jobs run on GitHub's `ubuntu-24.04`,
because `pypa/gh-action-pypi-publish` supports only GitHub's runners
([ADR-49](decisions.md#adr-49-github-actions-jobs-run-on-the-maintainers-self-hosted-runners)).

Package name: `sankey-studio` (<https://pypi.org/project/sankey-studio/>).

## One-time setup

1. On <https://pypi.org/manage/account/publishing/> add a **pending publisher**: project
   `sankey-studio`, owner `Axiumine`, repository `Sankey-Studio`, workflow `release.yml`,
   environment `pypi`. Do the same on <https://test.pypi.org/manage/account/publishing/> with
   environment `testpypi`. A pending publisher creates the project on the first upload and
   becomes a normal trusted publisher afterwards.
2. In the repository settings, Environments, create `testpypi` and `pypi`. Both deploy only from
   tags that match `v*` (deployment tag rule). On `pypi` set a required reviewer (the lead maintainer;
   add the co-owner as a second reviewer once they have a PyPI account): the workflow then stops after
   the TestPyPI upload and waits for an approval, which is the moment to install the TestPyPI files and
   try them.
3. After the first upload, add the co-owner as an Owner of the PyPI project (project page,
   Collaborators).
4. A ruleset on the repository, "v* tags: no deletion, no update, no force-push", stops a release tag from
   being deleted or moved ([ADR-43](decisions.md#adr-43-codeql-a-ruleset-on-main-and-signed-release-assets)). It does
   not restrict who may create a `v*` tag: the reviewer of the `pypi` environment is the lock for that.

## Making a release

1. Pick the version (SemVer; `0.x` while the API and the stored formats may still change). Set it in
   `pyproject.toml` and move the `[Unreleased]` entries of [CHANGELOG.md](../CHANGELOG.md) under
   `## [X.Y.Z] - YYYY-MM-DD`, with a fresh empty `[Unreleased]` above it.
2. Commit (`chore(release): X.Y.Z`) and get it onto `main`: the workflows of its pull request run
   the gates (`make gate-release` also runs them by hand, it needs your replica set).
3. Tag the same commit and push the tag. A signed tag is preferred:
   `git tag -s vX.Y.Z -m "Sankey Studio X.Y.Z"` then `git push origin vX.Y.Z`.
4. Watch the run in the Actions tab. `qodana` reads its token from Infisical ([Qodana and Infisical](#qodana-and-infisical)), and
   `testpypi` waits for it. `build` checks that the tag is on `main` and equals the version in
   `pyproject.toml`, builds the sdist and the wheel, runs `twine check --strict` and starts the
   installed wheel; `testpypi` uploads; `pypi` waits for your approval, then uploads.
5. Between `testpypi` and `pypi`, try the TestPyPI files in a clean environment:

   ```bash
   uv tool run --default-index https://pypi.org/simple --index https://test.pypi.org/simple \
     --index-strategy unsafe-best-match sankey-studio==X.Y.Z serve --port 8765
   ```

   TestPyPI also hosts unrelated packages that carry the names of our dependencies (0.2.0 met a
   `fastapi==1.0` that does not build), and `unsafe-best-match` can pick them. If the install fails
   while building a dependency, test the wheel alone: fetch it from
   `https://test.pypi.org/pypi/sankey-studio/X.Y.Z/json` (`urls`) into an empty directory, check its sha256
   there, and run `uv tool run --from ./sankey_studio-X.Y.Z-py3-none-any.whl sankey-studio serve --port 8765`;
   the dependencies then come from PyPI.

6. After the approval, check <https://pypi.org/project/sankey-studio/>: the description renders, the
   links work, and `uv tool install sankey-studio` installs the new version.
7. Create the GitHub release for the tag (notes from the CHANGELOG section) and attach the release
   assets ([Release assets](#release-assets)).

## Qodana and Infisical

Qodana runs only here, on a `vX.Y.Z` tag (`make qodana` runs it by hand). Its token, `QODANA_TOKEN`, is in
Infisical only, never in a GitHub secret: the `qodana` job logs in to Infisical with GitHub's OIDC token, as a
machine identity, and reads that one secret (`Infisical/secrets-action`, pinned by commit; [ADR-51](decisions.md#adr-51-the-qodana-token-is-read-from-infisical-with-oidc)).
It was set up on 2026-12-26 on `infisical.tdweb.it`, by hand in the web UI:

1. The project `Sankey Studio` (ID in the repository variable `INFISICAL_PROJECT_ID`) holds the secret
   `QODANA_TOKEN` in its Production environment, at the root folder `/`.
2. The machine identity `github-sankey-studio` (ID in `INFISICAL_IDENTITY_ID`) has no organisation role and is
   Viewer on that project, because it must read secret values. It has OIDC Auth and nothing else: no Universal
   Auth, so no client secret exists. Issuer and discovery URL `https://token.actions.githubusercontent.com`,
   audience `https://github.com/Axiumine` (the same as `github-axiboard`), access token valid for 1 hour, and as
   subject the **immutable** form of this repository (check it with
   `gh api repos/Axiumine/Sankey-Studio/actions/oidc/customization/sub`):
   `repo:Axiumine@286713559/Sankey-Studio@1414122235:ref:refs/tags/v*`. The name form
   `repo:Axiumine/Sankey-Studio:...` is refused while that setting is on, and a branch run is refused too
   (`subject not allowed`): only a tag can read the token.
3. The environment slug comes from the organisation variable `INFISICAL_ENVIRONMENT` (`prod`); set a repository
   variable of the same name to use another. `INFISICAL_SECRET_PATH` is only needed when the secret is not at the
   root. The organisation secrets `INFISICAL_URL` (the address) and `INFISICAL_CA_CERTS` (the PEM of the CA of the
   server's certificate) are shared with the other repositories. None of these values is a credential.
   To rotate the token, change the secret in Infisical; nothing in GitHub changes.

A setting that is missing fails the job with its name, before anything runs. The job runs on the organisation's
runners (ADR-49) and needs Docker, `curl` and access to Infisical and GitHub. The first tag is the first real run of
the Infisical login: read the log of `qodana` before you approve the `pypi` environment.

## Verifying a release

The files on PyPI carry a signed PEP 740 attestation (Sigstore) made by the release workflow, which
ties each file to this repository, `release.yml` and the `pypi` environment. Anyone can check that
the file they have was built there and was not changed:

```bash
uvx pypi-attestations verify pypi --repository https://github.com/Axiumine/Sankey-Studio \
  pypi:sankey_studio-0.1.0-py3-none-any.whl
```

`OK: <file>` means the attestation is valid for that exact file and was made by that repository. The
command fails when the file was altered (`subject does not match distribution digest`) or when
`--repository` names another repository. Use `pypi:sankey_studio-X.Y.Z.tar.gz` for the source
distribution. The release tag is signed too (`git tag -v vX.Y.Z`). Do not pass `--staging` for
files from TestPyPI: they are signed with the normal Sigstore root, so verify them with
`--provenance-file` and no `--staging`.

## Rebuilding a release

The files on PyPI can be rebuilt from the tag and compared byte for byte. This was checked for 0.1.0 on
2026-10-17 on another machine than the one that built the release (uv 0.12.17, hatchling 1.32.4):

```bash
mkdir /tmp/rebuild && git archive vX.Y.Z | tar -x -C /tmp/rebuild
cd /tmp/rebuild && env -u SOURCE_DATE_EPOCH uv build --out-dir ../rebuild-out
sha256sum ../rebuild-out/*   # compare with the digests on https://pypi.org/pypi/sankey-studio/X.Y.Z/json
```

The wheel and the sdist were identical to the PyPI files, and two builds in a row were identical to each
other. Leave `SOURCE_DATE_EPOCH` unset, as the release workflow does: another value changes the
timestamps in the archives but not their contents. The build tool `hatchling>=1.27` is resolved when the
package is built and is not locked, so a future hatchling that writes the archives differently can change
the hashes without any change to the source; if the hashes differ, compare the member lists and the
contents of the two archives first.

## Release assets

The release page carries the files that are on PyPI, so they can be fetched and checked without PyPI.
Use PyPI's files, not a local build: a rebuild is not claimed to be byte-identical.

1. Download the wheel and the sdist from the PyPI JSON (`https://pypi.org/pypi/sankey-studio/X.Y.Z/json`,
   the `urls` list) and compare each sha256 with the `digests` entry there.
2. Download the provenance of each file from
   `https://pypi.org/integrity/sankey-studio/X.Y.Z/<file>/provenance` (header
   `Accept: application/vnd.pypi.integrity.v1+json`) and turn it into a Sigstore bundle with
   `pypi_attestations` (run it with `uv run --no-project --with pypi-attestations python -I script.py`):

   ```python
   from pypi_attestations import Provenance
   prov = Provenance.model_validate_json(open(f"{name}.provenance.json", "rb").read())
   bundle = prov.attestation_bundles[0].attestations[0].to_bundle()
   open(f"{name}.sigstore.json", "w").write(bundle.to_json())
   ```

3. Verify each bundle before uploading: `Attestation.from_bundle(Bundle.from_json(...)).verify(
   GitHubPublisher(repository="Axiumine/Sankey-Studio", workflow="release.yml", environment="pypi"),
   Distribution.from_file(path))` must pass, and the same call with another repository must fail.
4. `gh release upload vX.Y.Z <wheel> <sdist> <wheel>.sigstore.json <sdist>.sigstore.json`.

## Things that cannot be undone

* A version number on PyPI (and on TestPyPI) is used for good: a file with the same name can never be
  uploaded again, even after a delete. A bad release is **yanked** on the project page and fixed by
  the next patch version.
* The upload carries the metadata of `pyproject.toml`, including the author's e-mail address, and
  the README as the project page.
* The sdist holds `src/`, the Markdown docs, `README.md`, `CHANGELOG.md`, `SECURITY.md`,
  `CONTRIBUTING.md` and `LICENSE` (`[tool.hatch.build.targets.sdist]`); tests, the agent skills and the
  scanner config stay out.

## Checking a build without uploading

```bash
uv build --out-dir /tmp/sankey-dist
uvx twine check --strict /tmp/sankey-dist/*
uv tool run --from /tmp/sankey-dist/sankey_studio-X.Y.Z-py3-none-any.whl --python 3.14 sankey-studio --help
```
