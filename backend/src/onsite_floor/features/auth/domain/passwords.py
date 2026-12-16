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
        try:
            return self._argon2.verify(password_hash, password)
        except VerificationError, InvalidHashError:
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        """Tell whether the hash was made with weaker parameters than the current ones and should be replaced."""
        return self._argon2.check_needs_rehash(password_hash)
