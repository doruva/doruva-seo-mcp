# Yayınlama rehberi (Doruva SEO MCP)

Bu belge paket sahibinin `doruva-seo-mcp` paketini PyPI'a, MCP Registry'ye ve diğer kataloglara nasıl
yayınlayacağını adım adım anlatır. Komutlar Windows PowerShell ve macOS/Linux için aynıdır (aksi
belirtilmedikçe).

## 0. Yayın öncesi kontrol listesi

1. Sürüm numarası üç yerde aynı olmalı:
   - `pyproject.toml` → `version = "1.0.0"`
   - `src/doruva_seo_mcp/__init__.py` → `__version__ = "1.0.0"`
   - `server.json` → hem en üstteki `version` hem `packages[0].version`
2. `CHANGELOG.md` güncel olmalı.
3. Testler ve lint temiz olmalı:

   ```bash
   uv sync
   uv run ruff check .
   uv run pytest            # canlı testler için internet gerekir; çevrimdışıysa: uv run pytest -m "not live"
   ```

4. Paketi derleyin ve yerelde deneyin:

   ```bash
   uv build                                   # dist/ altında .tar.gz ve .whl oluşur
   uvx --from dist/doruva_seo_mcp-1.0.0-py3-none-any.whl doruva-seo-mcp --version
   ```

5. `README.md` içinde şu satırın bulunduğundan emin olun (MCP Registry, PyPI sahipliğini bununla doğrular):

   ```
   <!-- mcp-name: io.github.doruva/doruva-seo-mcp -->
   ```

   PyPI'daki README bu satırı içermezse registry yayını reddeder. Satırı silmeyin.

## 1. PyPI

### 1.1 Hesap

1. https://pypi.org/account/register/ adresinden hesap açın (mümkünse `doruva` kurumuna ait bir e-posta ile).
2. **İki adımlı doğrulamayı (2FA)** açın; PyPI yayın için zorunlu tutar.
3. İsterseniz https://pypi.org/manage/organizations/ üzerinden bir "Doruva" organizasyonu oluşturup projeyi
   oraya taşıyabilirsiniz (zorunlu değil).

İlk denemeyi TestPyPI'da yapmak iyi bir alışkanlıktır: https://test.pypi.org (ayrı bir hesap gerekir).

### 1.2 Yöntem A: API token ile `uv publish` (elle yayın)

1. https://pypi.org/manage/account/token/ → **Add API token**.
   - İlk yayında proje henüz olmadığı için kapsam olarak "Entire account" seçmeniz gerekir.
   - İlk yayından sonra bu token'ı silip yalnızca `doruva-seo-mcp` projesiyle sınırlı yeni bir token oluşturun.
2. Token `pypi-` ile başlar. Bir parola yöneticisinde saklayın; depoya veya sohbetlere yapıştırmayın.
3. Yayınlayın:

   ```bash
   uv build
   uv publish --token pypi-XXXXXXXX
   ```

   Token'ı komut satırına yazmak istemiyorsanız ortam değişkeni kullanın:

   ```powershell
   # PowerShell
   $env:UV_PUBLISH_TOKEN = "pypi-XXXXXXXX"
   uv publish
   ```

   ```bash
   # macOS / Linux
   export UV_PUBLISH_TOKEN=pypi-XXXXXXXX
   uv publish
   ```

   TestPyPI için: `uv publish --publish-url https://test.pypi.org/legacy/ --token pypi-...`

4. Kontrol: https://pypi.org/project/doruva-seo-mcp/ açılmalı ve `uvx doruva-seo-mcp --version` çalışmalı.

Not: PyPI aynı sürüm numarasını ikinci kez kabul etmez. Hata yaparsanız sürümü yükseltin (ör. 1.0.1).

### 1.3 Yöntem B: GitHub Actions ile Trusted Publishing (önerilen)

Token saklamadan, GitHub'da bir **Release** yayınladığınızda otomatik yayın yapar. Depoda
`.github/workflows/publish.yml` hazır.

1. PyPI'da: https://pypi.org/manage/account/publishing/ → **Add a new pending publisher** (proje henüz
   yoksa "pending publisher" ile ilk yayını da Actions yapabilir):
   - PyPI project name: `doruva-seo-mcp`
   - Owner: `doruva`
   - Repository name: `doruva-seo-mcp`
   - Workflow name: `publish.yml`
   - Environment name: `pypi`
2. GitHub'da: depo → **Settings → Environments → New environment** → adı `pypi`. İsterseniz
   "Required reviewers" ekleyerek her yayını onaya bağlayabilirsiniz.
3. Yayın:

   ```bash
   git tag v1.0.0
   git push origin v1.0.0
   ```

   Ardından GitHub → **Releases → Draft a new release** → `v1.0.0` etiketini seçin → **Publish release**.
4. İş akışı sırasıyla: etiket/sürüm uyumunu kontrol eder, testleri çalıştırır, paketi derler, PyPI'a yükler
   ve (aşağıdaki bölüm 2.3) MCP Registry'ye yayınlar.

## 2. Resmî MCP Registry

Registry: https://registry.modelcontextprotocol.io. Sunucu adı `io.github.doruva/doruva-seo-mcp`;
`io.github.doruva` ad alanı GitHub'daki `doruva` hesabı/organizasyonu ile doğrulanır.

Önce paketin PyPI'da yayınlanmış olması gerekir (registry yalnızca meta veriyi tutar, paketi değil).

### 2.1 `mcp-publisher` kurulumu

- macOS/Linux (Homebrew): `brew install mcp-publisher`
- veya https://github.com/modelcontextprotocol/registry/releases sayfasından işletim sisteminize uygun
  `mcp-publisher` arşivini indirip PATH'e koyun (Windows için `mcp-publisher_windows_amd64.tar.gz`).

Kontrol: `mcp-publisher --help`

### 2.2 Elle yayın

Depo kök klasöründe (server.json'ın olduğu yerde):

```bash
mcp-publisher login github     # tarayıcıda GitHub cihaz kodu akışı açılır
mcp-publisher publish          # server.json'ı doğrular ve yayınlar
```

- `doruva` bir GitHub **organizasyonu** ise, giriş yapan kullanıcının organizasyon üyeliğinin **public**
  olması gerekir (GitHub → organizasyon → People → kendi adınız → "Public"). Aksi halde
  `io.github.doruva/*` için yetki hatası alırsınız.
- `server.json` şemasını yeni bir sürümle güncellemek gerekirse `mcp-publisher init` örnek bir dosya üretir;
  hatalarda önce `$schema` adresini registry belgelerindeki güncel adresle karşılaştırın.

Doğrulama:

```bash
curl "https://registry.modelcontextprotocol.io/v0/servers?search=io.github.doruva/doruva-seo-mcp"
```

### 2.3 GitHub Actions ile (otomatik)

`publish.yml` içindeki `mcp-registry` işi, PyPI yayınından sonra `mcp-publisher login github-oidc` ile
token'sız giriş yapar ve `mcp-publisher publish` çalıştırır. Ek ayar gerekmez; iş `id-token: write` iznini
kullanır. İlk yayını elle yapıp sonrakileri Actions'a bırakmak sorunsuz bir yöntemdir.

### 2.4 Yeni sürüm

1. Üç yerde sürümü yükseltin (bölüm 0), `CHANGELOG.md`'yi güncelleyin.
2. Commit + etiket + GitHub Release (Actions her şeyi yapar) **veya** elle `uv build && uv publish`, ardından
   `mcp-publisher publish`.

## 3. Diğer kataloglar

Registry'ye ek olarak şu dizinlere eklemek görünürlüğü artırır:

| Katalog | Nasıl |
| --- | --- |
| **Smithery** (https://smithery.ai) | GitHub ile giriş → "Add server" / "Publish" → depoyu seçin. Yerel (stdio) sunucular için kurulum komutu `uvx doruva-seo-mcp`. Gerekirse depoya bir `smithery.yaml` eklenir; formu güncel belgelerinden kontrol edin. |
| **Glama** (https://glama.ai/mcp/servers) | Herkese açık GitHub depolarını otomatik tarar. Görünmezse sitedeki "Add server" formunu kullanın. Depoya `glama.json` ekleyerek sahipliği talep edebilirsiniz (`{"$schema": "https://glama.ai/mcp/schemas/server.json", "maintainers": ["doruva"]}`). |
| **mcp.so** (https://mcp.so) | Sağ üstteki "Submit" ile depo adresini gönderin. |
| **PulseMCP** (https://www.pulsemcp.com) | "Submit" formu; resmî registry'den de veri çeker. |
| **MCP Market** (https://mcpmarket.com) | "Submit" formu. |
| **awesome-mcp-servers** (https://github.com/punkpeye/awesome-mcp-servers) | Depoyu fork edin, README'de uygun kategoriye (ör. "Marketing" veya "Search & Data Extraction") alfabetik sırayla tek satır ekleyin, PR açın. Örnek satır: `- [doruva/doruva-seo-mcp](https://github.com/doruva/doruva-seo-mcp) 🐍 🏠 - SEO audits, polite crawling, schema, robots.txt, sitemaps, PageSpeed and Search Console tools.` Simge kurallarını depodaki CONTRIBUTING'den kontrol edin. |
| **modelcontextprotocol/servers** (https://github.com/modelcontextprotocol/servers) | Topluluk sunucuları artık resmî registry üzerinden listeleniyor; README'ye PR kabul edilip edilmediğini güncel CONTRIBUTING belgesinden kontrol edin. |

GitHub deposunda ayrıca: açıklama (About), web sitesi `https://doruva.com`, konular (topics):
`mcp`, `mcp-server`, `seo`, `technical-seo`, `model-context-protocol`, `claude`, `python`; sosyal önizleme
görseli olarak **Settings → General → Social preview** bölümüne `.github/assets/social-preview.png`
yükleyin.

## 4. npm (ileride)

Şu an npm paketi yok. Node kullanıcıları için ileride `npx doruva-seo-mcp` çalıştıran ince bir npm sarmalayıcı
(ör. `uvx doruva-seo-mcp` başlatan küçük bir betik) eklenebilir; bu durumda `server.json`'a ikinci bir
`packages` girdisi (`"registryType": "npm"`) eklenir ve npm `package.json` dosyasına `"mcpName":
"io.github.doruva/doruva-seo-mcp"` alanı konur.

## 5. Sorun giderme

- **PyPI "File already exists"**: aynı sürüm tekrar yüklenemez; sürümü yükseltin.
- **Registry "package ownership validation failed"**: PyPI'daki README'de `mcp-name:` satırı yok ya da ad
  farklı. README'yi düzeltip yeni bir PyPI sürümü yayınlayın.
- **Registry "permission denied for namespace"**: GitHub girişi `doruva` hesabıyla yapılmamış veya
  organizasyon üyeliği gizli.
- **Trusted Publishing "invalid-publisher"**: PyPI'daki owner/repo/workflow/environment adları
  `publish.yml` ile birebir aynı olmalı.
