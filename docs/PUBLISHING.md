# Publishing `retryforge` to PyPI

Releases use **PyPI trusted publishing (OIDC)** from GitHub Actions.
There is no PyPI API token and no GitHub secret to create or rotate:
the workflow in [`.github/workflows/publish.yml`](../.github/workflows/publish.yml)
proves its identity to PyPI with a short-lived OIDC token
(`permissions: id-token: write`).

## One-time setup (maintainer: Its2Pawan)

### 1. Create a PyPI account

1. Go to <https://pypi.org/account/register/> and create an account.
2. Verify your email address.
3. Enable two-factor authentication (2FA) under
   **Account settings -> Authentication** — PyPI requires 2FA to publish.

### 2. Add the trusted publisher on PyPI

If `retryforge` does not exist on PyPI yet, add a **pending publisher**:

1. Log in at <https://pypi.org> and open
   <https://pypi.org/manage/account/publishing/>
   (Account settings -> **Publishing**).
2. Under **Add a new pending publisher**, fill in exactly:

   | Field | Value |
   |---|---|
   | PyPI Project Name | `retryforge` |
   | Owner | `Its2Pawan` |
   | Repository name | `retryforge` |
   | Workflow name | `publish.yml` |
   | Environment name | `pypi` |

3. Click **Add**. The pending publisher becomes the project's trusted
   publisher automatically on the first successful upload, which also
   creates the project.

If `retryforge` already exists on PyPI and you own it, instead open
<https://pypi.org/manage/project/retryforge/settings/publishing/>
(project **Manage -> Publishing**) and add a new publisher with the
same Owner / Repository name / Workflow name / Environment name values
above.

### 3. Create the `pypi` environment on GitHub

1. Open <https://github.com/Its2Pawan/retryforge/settings/environments>.
2. Click **New environment**, name it exactly `pypi`, and save.
   (Optional: add required reviewers so a human approves each release.)
3. Do **not** add any `PYPI_API_TOKEN` secret — trusted publishing
   replaces it.

## Cutting a release

1. Make sure `version` in `pyproject.toml` is the version you want to
   ship (currently `0.1.0`) and commit everything.
2. Tag and push the tag — the tag must be `v` + the `pyproject.toml`
   version:

   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```

3. The `Publish to PyPI` workflow then runs automatically:
   tests (`pytest`) -> `python -m build` -> upload to PyPI via
   `pypa/gh-action-pypi-publish@release/v1`. Watch it under the repo's
   **Actions** tab. If tests fail, nothing is published.
4. Verify the release at <https://pypi.org/project/retryforge/> and in a
   clean environment:

   ```bash
   pip install retryforge
   ```

## Troubleshooting

- **`invalid-publisher` / OIDC error:** one of Owner, Repository name,
  Workflow name (`publish.yml`, filename only — no path), or
  Environment name (`pypi`) on PyPI does not match GitHub exactly.
- **File already exists:** PyPI never allows re-uploading the same
  version, even after deleting it. Bump `version` in `pyproject.toml`,
  commit, and push a new tag.
- **Project name taken:** if someone else already owns `retryforge` on
  PyPI, the pending publisher cannot be created; the package would
  need a different PyPI name in `pyproject.toml` first.
- **Until the first publish**, users install straight from GitHub:
  `pip install git+https://github.com/Its2Pawan/retryforge`
