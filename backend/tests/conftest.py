"""测试环境：必须在导入 app 之前把数据目录指向临时目录，并清空模型 Key。"""

import os
import tempfile

_TMP_DIR = tempfile.mkdtemp(prefix="repomind-test-")
os.environ["DATA_DIR"] = _TMP_DIR
os.environ["EMBEDDING_API_KEY"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ["DATABASE_URL"] = ""
