import ssl
import urllib.request


def context():
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def open_url(url, data=None, headers=None, timeout=60):
    request = urllib.request.Request(
        url, data=data, headers={"User-Agent": "speech-coach", **(headers or {})}
    )
    return urllib.request.urlopen(request, timeout=timeout, context=context())
