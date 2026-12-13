"""StudentInfo - Consistent Student Data for Document Generation

Ensures all generated documents use the same student information:
- Name, DOB, Student ID
- Email
- Semester/Year dates
- University-specific styling
"""

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, Optional

# 日文校的兜底罗马字姓氏池：当姓名为汉字/假名（非 ASCII）时用它拼邮箱本地名，
# 否则会生成 "翔太.山田45@ritsumei.ac.jp" 这种投递不出去的地址。
_ROMAJI_LAST = (
    "sato", "suzuki", "takahashi", "tanaka", "watanabe", "ito", "yamamoto",
    "nakamura", "kobayashi", "kato", "yoshida", "yamada", "sasaki",
    "yamaguchi", "matsumoto", "inoue", "kimura", "hayashi", "shimizu",
    "yamazaki", "mori", "abe", "ikeda", "hashimoto", "ishikawa",
)


def _generate_student_id(id_format: str, id_prefix: str = "") -> str:
    """Generate student ID based on university format"""
    if id_format in ("10_digits", "11_digits", "12_digits", "9_digits", "8_digits", "7_digits"):
        # 10_digits 是日本国立大的格式（東京大学/京都大学/大阪大学），
        # 原来没有这个分支，全都落到 default 的 8 位 —— 学籍番号位数对不上校规。
        # 11/12_digits 是印度线的学籍番号（Anna University / 州立大学常见位数）。
        n = int(id_format.split("_")[0])
        return ''.join([str(random.randint(0, 9)) for _ in range(n)])
    elif id_format == "ss_roll":  # 印度工科常见：21CS1024 这种「年级+专业+序号」
        return f"{random.randint(20, 26)}{random.choice(['CS', 'EC', 'ME', 'IT', 'EE'])}{random.randint(1000, 9999)}"
    elif id_format == "N_8_digits":
        numbers = ''.join([str(random.randint(0, 9)) for _ in range(8)])
        return f"N{numbers}"
    elif id_format == "sid_8_digits":
        numbers = ''.join([str(random.randint(0, 9)) for _ in range(7)])
        return f"3{numbers}"
    elif id_format == "9_start_9":
        numbers = ''.join([str(random.randint(0, 9)) for _ in range(8)])
        return f"9{numbers}"
    else:
        # Default: 8-digit numeric
        return ''.join([str(random.randint(0, 9)) for _ in range(8)])


def _get_current_semester() -> tuple:
    """Get current semester and year"""
    now = datetime.now()
    month = now.month
    year = now.year
    
    if month <= 5:
        return "SPRING", year
    elif month <= 7:
        return "SUMMER", year
    else:
        return "FALL", year


def _get_academic_year() -> str:
    """Get current academic year (e.g., 2025-2026)"""
    now = datetime.now()
    if now.month >= 8:
        return f"{now.year}-{now.year + 1}"
    else:
        return f"{now.year - 1}-{now.year}"


@dataclass
class StudentInfo:
    """Holds consistent student information across all documents"""
    
    # Basic info
    first_name: str
    last_name: str
    birth_date: str  # YYYY-MM-DD format
    
    # University info
    school_name: str
    school_domain: str
    
    # Generated IDs (computed once)
    student_id: str = field(default="")
    email: str = field(default="")
    
    # Semester info
    semester: str = field(default="")
    year: int = field(default=0)
    academic_year: str = field(default="")
    
    # Dates for ID card
    issue_date: str = field(default="")
    expiry_date: str = field(default="")
    
    # University styling (optional)
    primary_color: tuple = field(default=(0, 50, 100))
    secondary_color: tuple = field(default=(100, 100, 100))
    portal_name: str = field(default="Student Portal")
    id_format: str = field(default="8_digits")
    
    def __post_init__(self):
        """Initialize computed fields after object creation"""
        # Generate student ID if not provided
        if not self.student_id:
            self.student_id = _generate_student_id(self.id_format)
        
        # Generate email if not provided
        if not self.email:
            # 本地名必须是 ASCII：姓名为日文汉字时，直接用 first_name[0]+last_name
            # 会拼出 "翔太.山田45@ritsumei.ac.jp" 这种根本发不出去的地址。
            # 非 ASCII 一律改用罗马字对照表，避免出现无法投递的邮箱。
            def _ascii_or_none(s: str) -> Optional[str]:
                s = (s or "").strip()
                if not s or not s.isascii():
                    return None
                return "".join(ch for ch in s.lower() if ch.isalnum())

            first_ascii = _ascii_or_none(self.first_name)
            last_ascii = _ascii_or_none(self.last_name)
            if first_ascii and last_ascii:
                patterns = [
                    f"{first_ascii[0]}{last_ascii}{random.randint(100, 999)}",
                    f"{first_ascii}.{last_ascii}{random.randint(10, 99)}",
                    f"{last_ascii}{first_ascii[0]}{random.randint(100, 999)}",
                ]
                stem = random.choice(patterns)
            else:
                # 罗马字姓名池（日文校常见组合），与汉字姓名解耦
                stem = (f"{random.choice(_ROMAJI_LAST)}"
                        f"{random.randint(10, 99)}")
            self.email = f"{stem}@{self.school_domain}"
        
        # Get semester info
        if not self.semester:
            self.semester, self.year = _get_current_semester()
        
        if not self.academic_year:
            self.academic_year = _get_academic_year()
        
        # Generate dates for ID card
        if not self.issue_date:
            today = datetime.now()
            issue = today - timedelta(days=random.randint(5, 30))
            self.issue_date = issue.strftime("%m/%d/%Y")
        
        if not self.expiry_date:
            self.expiry_date = f"05/31/{self.year + 1}"
    
    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"
    
    def to_dict(self) -> Dict:
        """Convert to dictionary for API submission"""
        return {
            "firstName": self.first_name,
            "lastName": self.last_name,
            "birthDate": self.birth_date,
            "email": self.email,
            "studentId": self.student_id,
            "school": self.school_name,
        }


def create_student_info(
    first_name: str,
    last_name: str,
    birth_date: str,
    university_config: Dict
) -> StudentInfo:
    """
    Factory function to create StudentInfo from university config
    
    Args:
        first_name: Student first name
        last_name: Student last name
        birth_date: Birth date (YYYY-MM-DD)
        university_config: University dict with name, domain, colors, etc.
    
    Returns:
        StudentInfo instance with all fields populated
    """
    # Parse hex colors if present
    primary_color = (0, 50, 100)  # Default dark blue
    secondary_color = (100, 100, 100)  # Default gray
    
    if "primary_color" in university_config:
        hex_color = university_config["primary_color"]
        if isinstance(hex_color, str) and hex_color.startswith("#"):
            primary_color = tuple(int(hex_color[i:i+2], 16) for i in (1, 3, 5))
    
    if "secondary_color" in university_config:
        hex_color = university_config["secondary_color"]
        if isinstance(hex_color, str) and hex_color.startswith("#"):
            secondary_color = tuple(int(hex_color[i:i+2], 16) for i in (1, 3, 5))
    
    return StudentInfo(
        first_name=first_name,
        last_name=last_name,
        birth_date=birth_date,
        school_name=university_config.get("name", "University"),
        school_domain=university_config.get("domain", "university.edu"),
        primary_color=primary_color,
        secondary_color=secondary_color,
        portal_name=university_config.get("portal_name", "Student Portal"),
        id_format=university_config.get("id_format", "8_digits"),
    )
