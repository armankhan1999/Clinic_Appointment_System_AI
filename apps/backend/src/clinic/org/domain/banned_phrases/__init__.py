"""The banned-claim list for doctor profiles (E09-S06; NMC advertising rules). Content reviewers own it; a
change is a new version module, and the version is recorded with every check result."""

from clinic.org.domain.banned_phrases.v1 import PHRASES, VERSION

__all__ = ["PHRASES", "VERSION"]
