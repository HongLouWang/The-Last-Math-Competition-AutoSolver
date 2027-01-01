---
title: "Build System & Distribution"
outline: deep
---

# Build System & Distribution

<details>
<summary>Relevant Source Files</summary>

- [`.github/workflows/build.yml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/build.yml)
- [`requirements-build.txt`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/requirements-build.txt)
- [`entrypoint.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/entrypoint.py)

</details>

The build system and distribution pipeline for `tlmc-terminal` is designed to produce cross-platform, standalone executables for macOS, Windows, and Ubuntu. The system leverages GitHub Actions for automated building, testing, and packaging, ensuring that users can run the terminal client without a local Python environment. The distribution process includes generating a unified bundle with a manifest and integrity checksums to facilitate reliable updates and deployments.

## CI/CD Pipeline Architecture

The project utilizes a multi-stage GitHub Actions workflow to handle code quality, binary compilation, and release packaging.

### Continuous Integration (CI)
The CI workflow handles initial validation of the codebase before any build attempts. It includes security scanning via Gitleaks and headless TUI testing to ensure the terminal interface functions correctly in automated environments.

```mermaid
graph TD
    A["Push / PR"] --> B(Gitleaks Scan)
    B --> C(Python 3.12 Setup)
    C --> D(Install Dependencies)
    D --> E(Ruff Linting)
    E --> F(Headless TUI Tests)
```

Sources: [.github/workflows/ci.yml:1-49](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/ci.yml#L1-L49)

### Build Executables Workflow
The build process is triggered on pushes to the `main` branch or when a version tag (e.g., `v*`) is created. It uses a matrix strategy to compile binaries for three target operating systems simultaneously.

| Target | OS Runner | Binary Name | Extension |
| :--- | :--- | :--- | :--- |
| macos | macos-latest | tlmc-terminal-macos | (none) |
| windows | windows-latest | tlmc-terminal-windows | .exe |
| ubuntu | ubuntu-latest | tlmc-terminal-ubuntu | (none) |

Sources: [.github/workflows/build.yml:1-47](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/build.yml#L1-L47)

## Distribution Packaging

Once the individual binaries are built, a secondary workflow, `Package Release Bundle`, aggregates them into a single distribution artifact.

### Unified Bundle Generation
This stage downloads the artifacts from the successful build run and generates a `manifest.json` and a `SHA256SUMS.txt` file for integrity verification.

```mermaid
sequenceDiagram
    participant W as Workflow Dispatch
    participant G as GitHub API
    participant P as Python Script
    participant A as Artifact Storage

    W->>G: Resolve Build Run ID
    G-->>W: Return Run Metadata
    W->>G: Download Binaries (macOS, Win, Ubuntu)
    W->>P: Run Verification Script
    activate P
    P->>P: Calculate SHA256 Sums
    P->>P: Create manifest.json
    P-->>W: Manifest Data
    deactivate P
    W->>A: Upload Unified Bundle
    A-->>W: Success
```

Sources: [.github/workflows/package-bundle.yml:1-47](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/package-bundle.yml#L1-L47), [.github/workflows/package-bundle.yml:77-107](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/package-bundle.yml#L77-L107), [.github/workflows/package-bundle.yml:119-147](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/package-bundle.yml#L119-L147)

### Manifest Schema
The `manifest.json` provides metadata about the build environment and the included artifacts, allowing downstream tools to verify the provenance of the binaries.

| Field | Type | Description |
| :--- | :--- | :--- |
| `repository` | string | The GitHub repository name |
| `build_run_id` | integer | ID of the source build workflow run |
| `head_sha` | string | Git commit SHA of the build |
| `created_at_utc` | string | ISO timestamp of bundle creation |
| `artifacts` | object | Map of platform keys to path, size, and sha256 |

Sources: [.github/workflows/package-bundle.yml:119-147](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/package-bundle.yml#L119-L147)

## GitHub Integration & Proof Links

A critical component of the distribution and reporting system is the generation of deep links to GitHub artifacts. This logic is used within the UI to link users directly to Lean proofs, reports, and specific commits.

### Link Generation Logic
The `build_github_proof_links` function normalizes repository slugs and submission directories to construct canonical URLs for the frontend.

```mermaid
graph TD
    A[Input Parameters] --> B{Normalize Repo}
    B -- Success --> C{Normalize Sub Dir}
    B -- Fail --> X[Return None]
    C -- Success --> D[Construct Base URL]
    C -- Fail --> X
    D --> E["Generate Lean/Tex/PDF Links"]
    E --> F[Return GithubProofLinks]
```

Sources: [src/tlmc_terminal/utils/github_links.py:1-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/utils/github_links.py#L1-L53), [src/tlmc_terminal/utils/github_links.py:43-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/utils/github_links.py#L43-L90)

### URL Normalization
The system handles various input formats for repositories, including full HTTPS URLs and SSH-style strings, stripping `.git` suffixes and "your-github-id" placeholders to ensure valid links.

```python
def _normalize_repo(repo: str | None) -> str | None:
    if not repo:
        return None
    cleaned = repo.strip()
    cleaned = re.sub(r"^https?://github\.com/", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.strip("/")
    cleaned = re.sub(r"\.git$", "", cleaned, flags=re.IGNORECASE)
    # ... validation logic ...
    return cleaned if _REPO_SLUG_RE.match(cleaned) else None
```
Sources: [src/tlmc_terminal/utils/github_links.py:22-34](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/utils/github_links.py#L22-L34)

## Verification and Testing
The build system's utility functions are verified through a suite of tests that simulate various repository and directory structures, ensuring that the generated links correctly point to the intended GitHub resources.

Sources: [tests/test_i18n_and_utils.py:44-94](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L44-L94), [tests/test_i18n_and_utils.py:82-115](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L82-L115)

---

## Related Chapters

- [Getting Started & CLI Usage](./02-getting-started.md)
