import json
import os

from . import BasePlugin, Credentials, CredentialsError, run, select, unlocker

PASSWORD_ENV = "GOLD_BW_PASSWORD"  # noqa: S105


class Plugin(BasePlugin):
    """Logins from Bitwarden, using the `bw` CLI. Asks for the password if BW_SESSION isn't a current session."""

    # Session key from unlocking, shared by the importers and kept until gold exits
    session: str | None = None

    async def get(self, name: str, mfa: bool = False) -> Credentials:
        self.logger.debug("Getting %s credentials", name)
        await unlocker.once(self._ensure_unlocked)
        items = json.loads(await self._bw("list", "items", "--search", name))
        item = select([i for i in items if i.get("login")], name)
        totp = (await self._bw("get", "totp", item["id"])).strip() if mfa else None
        return Credentials(item["login"]["username"], item["login"]["password"], totp)

    async def _ensure_unlocked(self):
        status = json.loads(await self._bw("status"))["status"]
        if status == "unauthenticated":
            raise CredentialsError("bitwarden: not logged in, run `bw login` first")
        if status != "unlocked":
            await unlocker.prompt("Bitwarden master password", self._unlock)

    async def _unlock(self, password: str):
        # Passed in the environment, as arguments are visible to other users
        args = ("unlock", "--raw", "--passwordenv", PASSWORD_ENV)
        code, stdout, stderr = await run("bw", *args, env={PASSWORD_ENV: password})
        session = stdout.strip()
        if code or not session:
            # The error for a wrong password is an obscure one about decryption
            self.logger.warning("bitwarden: %s", stderr)
            raise CredentialsError("Unable to unlock Bitwarden: is the password correct?")
        Plugin.session = session
        self.logger.info("Unlocked Bitwarden")

    async def _bw(self, *args: str) -> str:
        env = {"BW_SESSION": self.session} if self.session else {}
        code, stdout, stderr = await run("bw", *args, env=env)
        if code:
            raise CredentialsError(f"bitwarden: {stderr}")
        if stderr:
            self.logger.warning("bitwarden: %s", stderr)
        return stdout
