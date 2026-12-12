"""BU-14 资料管理 —— 上传书籍、切块、关联人物。"""

from digital_person.core.bu.material_library.material_library import (
    MaterialLibraryService,
)
from digital_person.core.bu.material_library.material_library_base import (
    MaterialLibraryServiceBase,
)

__all__ = ["MaterialLibraryService", "MaterialLibraryServiceBase"]
