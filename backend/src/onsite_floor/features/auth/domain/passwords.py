"""Hashing and checking of passwords.

A password is never stored. The database keeps its hash: a string made from the password by a one-way function, from
which the password cannot be restored. To check a password at sign-in, the same function is applied to what the user
typed and the result is compared with the stored string.

The algorithm is argon2id. It is deliberately slow and needs a lot of memory, so that someone who has stolen the
hashes pays a lot for every guess. Everything needed to check a hash (the algorithm, its parameters and the random
salt) is written inside the hash string itself, which looks like this:$argon2id$v=19$m=65536,t=3,p=4$<salt>$<hash>

Because of that, the parameters can be made stricter later: old hashes keep working, and `needs_rehash` tells which
of them should be replaced with a new one the next time the user signs in.
"""

import secrets
from functools import cached_property

from argon2 import PasswordHasher as _Argon2
from argon2 import Type
from argon2.exceptions import InvalidHashError, VerificationError
from argon2.profiles import RFC_9106_LOW_MEMORY


class PasswordHasher:
    """Makes and checks password hashes with argon2id.

    The defaults are the "low memory" profile of RFC 9106 (64 MiB of memory, 3 passes, 4 threads): the profile the
    RFC recommends when the server cannot give the algorithm 2 GiB per hash. A hash takes tens of milliseconds, so
    code that runs in the event loop must call these methods through `asyncio.to_thread`.

    Tests can pass cheap parameters to run fast; the application uses the defaults.
    """

    def __init__(
        self,
        *,
        time_cost: int = RFC_9106_LOW_MEMORY.time_cost,
        memory_cost: int = RFC_9106_LOW_MEMORY.memory_cost,
        parallelism: int = RFC_9106_LOW_MEMORY.parallelism,
    ) -> None:
        """Set the cost of one hash.

        Args:
            time_cost: Number of passes over the memory.
            memory_cost: Memory used by one hash, in kibibytes.
            parallelism: Number of threads that work on one hash.
        """
        self._argon2 = _Argon2(time_cost=time_cost, memory_cost=memory_cost, parallelism=parallelism, type=Type.ID)

    def hash(self, password: str) -> str:
        """Make a hash of the password. Every call gives a different string, because the salt is random."""
        return self._argon2.hash(password)

    def verify(self, password_hash: str, password: str) -> bool:
        """Tell whether the password matches the hash.

        A string that is not a hash at all gives `False` too, and not an error: the caller needs one answer
        ("not accepted"), whatever is wrong with the stored value.
        """
        return self._verify(password_hash, password)

    def _verify(self, password_hash: str, password: str) -> bool:
        """The check itself, shared by `verify` and `check_dummy`."""
        try:
            return self._argon2.verify(password_hash, password)
        except VerificationError, InvalidHashError:
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        """Tell whether the hash was made with weaker parameters than the current ones and should be replaced."""
        return self._argon2.check_needs_rehash(password_hash)

    @cached_property
    def _dummy_hash(self) -> str:
        """A hash of a password that nobody knows, made with the parameters of this hasher."""
        return self.hash(secrets.token_urlsafe(16))

    def check_dummy(self, password: str) -> None:
        """Do the work of a check against a hash that belongs to nobody, and give no answer.

        Checking a password takes tens of milliseconds, and refusing a login that does not exist would take
        microseconds. The difference lets anyone ask "is there a user with this login?" and measure the time of the
        answer. Code that has no hash to check calls this, so that every refusal costs the same.
        """
        self._verify(self._dummy_hash, password)


# Small letters and digits without those that are easy to mix up when a password is copied by hand: 0 and o, 1 and l, i.
_EASY_TO_READ = "abcdefghjkmnpqrstuvwxyz23456789"
_GROUPS = 4
_GROUP_LENGTH = 4


def new_temporary_password() -> str:
    """Make a random password to be shown once and replaced by its owner, such as `k7fm-x2pd-93hq-wzta`.

    It has 16 random characters out of 31, about 79 bits: far too many combinations to guess.
    """
    return "-".join("".join(secrets.choice(_EASY_TO_READ) for _ in range(_GROUP_LENGTH)) for _ in range(_GROUPS))
