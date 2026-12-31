"""Environment for Android system executables launched by the bundled engine."""
import os


def system_env() -> dict[str, str]:
    # gp.sh points Python at the bundled Termux libraries. Android 17's
    # libdng_sdk expects the system libjxl, not Termux's split implementation.
    # Keep the parent and its Python helpers intact, including across threads.
    env = os.environ.copy()
    env.pop("LD_LIBRARY_PATH", None)
    return env
