"""Random Name Generator using Faker for realistic names."""
import random

try:
    from faker import Faker
    fake = Faker("en_US")
    HAS_FAKER = True
except ImportError:
    HAS_FAKER = False


class NameGenerator:
    """English Name Generator (Faker-backed when available)."""

    @classmethod
    def generate(cls):
        """Generate a realistic English full name."""
        if HAS_FAKER:
            first = fake.first_name()
            last = fake.last_name()
        else:
            # Fallback to simple list if Faker is not installed
            firsts = ["James", "John", "Robert", "Michael", "William", "David",
                      "Richard", "Joseph", "Thomas", "Charles", "Emma", "Olivia",
                      "Ava", "Sophia", "Isabella", "Mia", "Charlotte", "Amelia"]
            lasts = ["Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia",
                     "Miller", "Davis", "Rodriguez", "Martinez", "Hernandez",
                     "Lopez", "Gonzalez", "Wilson", "Anderson", "Thomas"]
            first = random.choice(firsts)
            last = random.choice(lasts)

        return {
            "first_name": first,
            "last_name": last,
            "full_name": f"{first} {last}",
        }


def generate_birth_date():
    """Generate a random birth date (2000-2005) in YYYY-MM-DD format."""
    year = 2000 + random.randint(0, 5)
    month = str(random.randint(1, 12)).zfill(2)
    day = str(random.randint(1, 28)).zfill(2)
    return f"{year}-{month}-{day}"
