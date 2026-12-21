# Load test

3000 files (150 scanned) sent 8 at a time to a server held to 1 core(s).

- Stored and answered: all in 138.9 s (each answer: median 0.316 s, slowest 1.865 s)
- Read: all in 834.4 s, 215.7 files a minute
- Became cases: 3000 of 3000. Failed requests: 0
- Case list afterwards: 0.321 s, 63 KB sent
- Most memory in use, server and reader: 1007 MB

| Screen, while the files were being read | Loads | Median | 95 in 100 | Slowest |
| --- | --- | --- | --- | --- |
| Case list | 849 | 0.269 s | 0.438 s | 0.982 s |
| One case | 849 | 0.109 s | 0.392 s | 1.082 s |
| My account | 849 | 0.003 s | 0.08 s | 0.313 s |
| Waiting files | 849 | 0.034 s | 0.218 s | 0.859 s |

**Passed.**
