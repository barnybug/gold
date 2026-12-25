import json
import subprocess

from . import BasePlugin, Credentials, CredentialsError, on_exit, run, select, unlocker


def lock():
    try:
        subprocess.run(["bramble", "lock"], stdin=subprocess.DEVNULL, capture_output=True, timeout=10)  # noqa: S603, S607
    except (OSError, subprocess.TimeoutExpired):
        pass  # exiting, so there's nowhere to report this


class Plugin(BasePlugin):
    """Logins from the selected Bramble vault, using the `bramble` CLI.

    Asks for the password if the vault is locked, and then locks it again on exit.
    """

    lock_on_exit = False

    async def get(self, name: str, mfa: bool = False) -> Credentials:
        self.logger.debug("Getting %s credentials", name)
        await unlocker.once(self._ensure_unlocked)
        # Searching also matches parts of names, addresses and notes
        found = await self._bramble("search", name, "--type", "login")
        entry_id = select(found["entries"], name)["id"]
        fields = (await self._bramble("get", entry_id))["entry"]["fields"]
        for key in ("username", "password"):
            if not fields.get(key):
                raise CredentialsError(f"bramble: {name!r} has no {key}")
        totp = (await self._bramble("totp", entry_id))["code"] if mfa else None
        return Credentials(fields["username"], fields["password"], totp)

    async def _ensure_unlocked(self):
        status = await self._bramble("status")
        selected, unlocked = status["selected"], status["unlocked"]
        if not selected:
            raise CredentialsError("bramble: no vault is selected")
        if unlocked and unlocked["id"] == selected["id"]:
            return

        async def unlock(password: str):
            await self._bramble("unlock", selected["id"], "--master-password-stdin", stdin=password + "\n")
            if not Plugin.lock_on_exit:
                Plugin.lock_on_exit = True
                on_exit(lock)
            self.logger.info("Unlocked %s", selected["name"])

        await unlocker.prompt(f"Bramble master password for {selected['name']}", unlock)

    async def _bramble(self, *args: str, stdin: str = "") -> dict:
        code, stdout, stderr = await run("bramble", *args, "--json", stdin=stdin)
        try:
            result = json.loads(stdout)
        except json.JSONDecodeError:
            # Leave out the original exception, as it has the output
            result = {"success": False, "error": stderr or f"unexpected output (exit code {code})"}
        if not result["success"]:
            raise CredentialsError(f"bramble: {result['error']}")
        return result
