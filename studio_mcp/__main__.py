import asyncio
import sys

from . import oauth
from .errors import StudioError


def main() -> None:
    a = sys.argv[1:]
    if a[:1] == ["login"] and len(a) == 2:
        try:
            asyncio.run(oauth.login(a[1], on_url=lambda u: print(f"브라우저가 열리지 않으면 이 주소를 여세요:\n{u}")))
            print(f"{a[1]} 로그인 완료")
        except StudioError as e:
            print(e); sys.exit(1)
    elif a[:1] == ["status"]:
        try:
            for p, s in oauth.status().items():
                print(p, s)
        except StudioError as e:
            print(e); sys.exit(1)
    else:
        from .server import main as serve
        serve()


main()
