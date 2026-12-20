# 🎬 Trakt.tv → Letterboxd

Trakt’taki film geçmişinizi, puanlarınızı ve listelerinizi Letterboxd’ye aktarmak için yerel CSV dosyaları hazırlayan bir Python betiği.

> [!IMPORTANT]
> **Durum · Deneysel iskelet**.
> Betik yalnızca ilk sayfayı okur. Geçmişiniz eksik olabilir ve aynı filmi birden fazla kez izlediyseniz tek kayıt kalır. CSV dosyalarını Letterboxd’ye kendiniz yüklersiniz.

## Hangi veriler aktarılır?

| İçerik | CSV dosyası | İşleme biçimi |
| --- | --- | --- |
| Film günlüğü | `letterboxd_watched_films_diary.csv` | İzleme tarihini ve eşleşen puanı aynı satıra yazar. |
| İzleme listesi | `letterboxd_watchlist.csv` | Film adını, yılı, IMDb ve TMDb kimliklerini yazar. |
| Özel listeler | `letterboxd_list_<liste_adı>.csv` | Her dolu liste için ayrı dosya oluşturur. Dosya adında liste bağlantısındaki kısa adı kullanır. |

Betik IMDb kimliği olmayan filmleri atlar. Aynı kimlik birden fazla kez gelirse API yanıtında son işlenen kayıt kalır. Bu kayıt en yeni izleme olmayabilir. Diziler kapsam dışındadır.

**Geliştirme hedefleri** arasında tüm sayfaları okuma, tekrar izlemeleri ayrı günlük kayıtları olarak koruma ve erişim belirteçlerini otomatik yenileme yer alır.

## Örnek günlük kaydı

Trakt’ta *The Matrix* için verdiğiniz **9/10**, CSV’de **4,5/5** olur. Betik puanı ikiye böler ve `Review` alanını boş bırakır.

```csv
Title,Year,WatchedDate,Rating,imdbID,tmdbID,Review
The Matrix,1999,2023-05-15,4.5,tt0133093,603,
```

## Hızlı başlangıç

Git ve güncel bir Python 3 sürümü gerekir. Aşağıdaki komutları kişisel, bulutla eşitlenmeyen bir klasörde çalıştırın. Betiğin tek harici bağımlılığı `requests` paketidir.

> [!WARNING]
> Betik, uygulama sırrını ve erişim bilgilerini çalıştığı klasördeki `trakt_config.json` dosyasına **düz metin** olarak kaydeder. Terminalde yazdıklarınız görünür. Yapılandırmayı, PIN’i, terminal çıktısını ve kişisel CSV dosyalarınızı paylaşmayın.

### 1. Ortamı hazırlayın

```sh
git clone https://github.com/aktastarik/Trakt.tv-to-letterboxd-data-transfer-scripti.git trakt-csv
mkdir trakt-verilerim
cd trakt-verilerim
```

**macOS / Linux**

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r ../trakt-csv/requirements.txt
```

**Windows PowerShell**

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r ../trakt-csv/requirements.txt
```

### 2. Trakt erişimini ayarlayın

1. [Trakt uygulamaları](https://trakt.tv/oauth/applications) sayfasında kendi uygulamanızı oluşturun. Betikteki `Redirect URI` değeri `urn:ietf:wg:oauth:2.0:oob` şeklindedir.
2. Aynı terminalde, hâlâ `trakt-verilerim` klasöründeyken aşağıdaki komutu çalıştırın. Parantezli bölüm dosya adına dahildir.

   ```sh
   python "../trakt-csv/trakt_to_letterboxd_migrator.py (İskelet Kod)"
   ```

3. İlk çalıştırmada `Client ID` ve `Client Secret` değerlerini girin. Betik PIN istediğinde Trakt’ta uygulamanız için **Authorize** seçeneğini kullanın ve aldığınız PIN’i terminale girin. Betik sonraki çalıştırmalarda da PIN ister.

### 3. CSV dosyalarını kontrol edin

Dosyaları `trakt-verilerim` klasöründe bulabilirsiniz. Boş sonuçlar için dosya oluşturulmaz. Yeniden çalıştırmadan önce eski çıktıları taşıyın. Aynı adlı dosyaların üzerine yazılabilir veya önceki çalıştırmadan kalan dosyalar sizi yanıltabilir.

Letterboxd verilerinizi yedekleyin. Önce birkaç satırlık bir kopyayı içe aktarın. Onaylamadan önce film eşleşmelerini, tarihleri ve puanları kontrol edin. İzleme listenizi ve özel listelerinizi ilgili listeye ayrı ayrı yükleyin.

## Sorun giderme

- **PIN reddedilirse** uygulama bilgilerini ve yönlendirme adresini kontrol edip yeni PIN alın.
- **Dosya eksikse** terminalde API hatası olup olmadığına bakın. İstek sınırına ulaştıysanız tekrar denemeden önce bekleyin.
- **Hata bildirirken** Python sürümünüzü, işletim sisteminizi ve kişisel bilgilerden arındırılmış hata mesajını ekleyin.

## Yıldız geçmişi

[Star History’de aç](https://www.star-history.com/#aktastarik/Trakt.tv-to-letterboxd-data-transfer-scripti&Date) · İlk yıldız gelene kadar grafik boş görünebilir.

[![Trakt.tv → Letterboxd projesinin GitHub yıldız geçmişi](https://api.star-history.com/svg?repos=aktastarik/Trakt.tv-to-letterboxd-data-transfer-scripti&type=Date)](https://www.star-history.com/#aktastarik/Trakt.tv-to-letterboxd-data-transfer-scripti&Date)
