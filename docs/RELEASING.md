# Once, for a new project

- The branch everything happens on is called `main`.
- Under *Settings, Advanced Security*, switch on *Private vulnerability reporting*. [SECURITY.md](../SECURITY.md) sends people there.
- Sky runs Claude Code. Whoever publishes a program that does has to agree to Anthropic's Commercial Terms, whatever they charge for it, and
  every user has to sign in for themselves, in Claude Code, which stays as Anthropic ships it:
  [the rules](https://code.claude.com/docs/en/legal-and-compliance). Names and logos of others may only be mentioned in plain words.

# A new version

1. Change `__version__` in `sky/__init__.py`, and give it a `## 1.2.0` with what's new on top of [CHANGELOG.md](../CHANGELOG.md).
2. Commit, then `git tag v1.2.0` and `git push origin main v1.2.0`.
3. *Release* under Actions runs the tests, builds the zip and puts it into a draft on the Releases page. Get that zip, try it on a real PC, and
   run the check-up in it.
4. Publish the draft. From then on every Sky that may look for updates finds it within a day, as long as it is marked as the latest one.

Whoever wants to know where a zip comes from can ask GitHub: `gh attestation verify Sky-1.2.0-windows.zip --repo OWNER/NAME`. GitHub only
vouches for what it built while the project was public. For a tag from before that, delete the draft, then *Actions, Release, Run workflow*
and choose the tag instead of `main`.

## Signing

Windows warns about Sky because nobody has signed it. [SignPath Foundation](https://signpath.org) signs open-source projects for free. It wants a
public project with a history and releases, so this is for a little later: apply there, add their step between the build and the attestation in
[release.yml](../.github/workflows/release.yml), and take the warning out of the README.

## Trying the workflows without a release

*Tests* builds the same zip for every push to `main` and every pull request and keeps it for two weeks. A copy that is built at home doesn't know where it came
from, so it never looks for updates. `SKY_ORIGIN=owner/name uv run packaging/build.py` makes one that does.
