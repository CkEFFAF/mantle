# 离线口令拒绝表

`common-passwords.txt` 存放 10,000 个 SHA-1 前缀，每行是前 16 位小写十六进制字符。此文件只用于判断新口令是否在已知不安全口令表中。Mantle 用 Argon2id 与 pepper 存储账户口令。

数据取自 Mark Burnett 于 2015 年发布到公有领域的 XATO 数据集。SecLists 提供整理过的重复口令子集，本表取其中经 NFKC 规范化、长度为 10–1024 个 Unicode 字符的前 10,000 个不同散列前缀，然后按字典序排列。文件中没有原始口令和账号名。[数据集出处](https://research.tees.ac.uk/files/84197000/phd-thesis-publishedver-saul-johnson-m2082166.pdf#page=152) · [固定版本的整理数据](https://github.com/danielmiessler/SecLists/blob/2e3e92569043d24297ca6c35070078e5cf41651e/Passwords/Common-Credentials/xato-net-10-million-passwords-dup.txt)

| 内容 | SHA-256 |
| --- | --- |
| 上游文件 | `f1747005da8374ce50b4edec1b8e6057cafb2487ac7c49267b76702325e434c8` |
| 拒绝表（LF 换行） | `aa671e0c9ac052714e23ca914e0160d25cb7c4ac744bff83d4e0d4b2717511b1` |

SecLists 的 MIT 许可随此表保存在 [SECLISTS-LICENSE](SECLISTS-LICENSE)。
