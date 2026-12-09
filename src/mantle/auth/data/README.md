# 离线口令拒绝表

`common-passwords.txt` 存放 10,000 个 scrypt 摘要，每行是 8 字节摘要的小写十六进制编码。输入为经 NFKC 规范化的 UTF-8，配置为 `salt=b"Mantle password denylist v1"`, `N=4096`, `r=8`, `p=1`。此文件只用于阻止设置已知不安全的新口令。Mantle 用 Argon2id 与 pepper 存储账户口令。

数据取自 Mark Burnett 于 2015 年发布到公有领域的 XATO 数据集。SecLists 提供整理过的重复口令子集。本表按上游顺序选取前 10,000 个不同的 NFKC 规范化口令，长度为 10–1024 个 Unicode 字符，派生摘要后按字典序排列。表内只存摘要。[数据集出处](https://research.tees.ac.uk/files/84197000/phd-thesis-publishedver-saul-johnson-m2082166.pdf#page=152) · [固定版本的整理数据](https://github.com/danielmiessler/SecLists/blob/2e3e92569043d24297ca6c35070078e5cf41651e/Passwords/Common-Credentials/xato-net-10-million-passwords-dup.txt)

| 内容 | SHA-256 |
| --- | --- |
| 上游文件 | `f1747005da8374ce50b4edec1b8e6057cafb2487ac7c49267b76702325e434c8` |
| 拒绝表（LF 换行） | `3110d1086694d14cbfbf45cd6e167cb634546ab98303d48b2d97938ce03fc73d` |

SecLists 的 MIT 许可随此表保存在 [SECLISTS-LICENSE](SECLISTS-LICENSE)。
