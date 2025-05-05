import asyncio
import json
import logging
import os

logger = logging.getLogger(__name__)


def authenticate():
    if session := os.getenv("BW_SESSION"):
        logger.info("Using bitwarden session from environment")
        return session
    # TODO: Implement bitwarden password authentication
    # logger.info("Authenticating bitwarden session")
    # session = subprocess.check_output(["bw", "unlock", "--raw"]).decode("utf-8")
    # return session
    raise NotImplementedError("Bitwarden password authentication not implemented")


async def credentials(bw_session: str, search: str):
    logger.debug(f"Getting {search} credentials")
    args = ["--session", bw_session, "list", "items", "--search", search]
    proc = await asyncio.create_subprocess_exec(
        "bw",
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if stderr:
        logger.error("bitwarden error: %s", stderr.decode("utf-8"))
    results = json.loads(stdout)
    assert len(results) == 1
    email = results[0]["login"]["username"]
    password = results[0]["login"]["password"]
    return email, password
