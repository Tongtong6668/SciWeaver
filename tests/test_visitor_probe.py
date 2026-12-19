from unittest.mock import MagicMock, patch

import pytest
import requests

from sciweaver.llm.byok import make_client
from sciweaver.llm.client import LLMError


@pytest.mark.parametrize("status", [200, 401, 403, 404, 429, 503, 302, 0])
def test_probe(status):
    key = "dummy-private-test"
    client = make_client("OpenAI", "", key)
    with patch("requests.Session") as session:
        http = session.return_value.__enter__.return_value
        response = MagicMock(status_code=status)
        response.iter_content.return_value = [b'{"choices":[{"message":{"content":"OK"}}]}']
        http.post.return_value.__enter__.return_value = response
        if not status:
            http.post.side_effect = requests.Timeout(key)
        if status == 200:
            assert client.test_connection() is None
        else:
            with pytest.raises(LLMError) as exc:
                client.test_connection()
            assert key not in str(exc.value)
        assert http.post.call_count == 1
        args = http.post.call_args.kwargs
        assert args["allow_redirects"] is False
        assert args["json"]["max_tokens"] == 16
        assert args["json"]["messages"] == [{"role": "user", "content": "Reply only OK."}]
        assert client.request_count == 1
    client.close()
