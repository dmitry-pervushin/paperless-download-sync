from types import SimpleNamespace

import pytest

from paperless_import_common import pdf_capture


class Route:
    def __init__(self, identity='document', status=200, content=b'%PDF-1.7\ncontent'):
        self.request = SimpleNamespace(identity=identity,url='https://example.test/document')
        self.response = SimpleNamespace(status=status, headers={'content-type':'application/pdf'}, body=lambda: content)
        self.fetched = self.continued = self.fulfilled = self.aborted = False

    def continue_(self): self.continued = True
    def fetch(self, **kwargs):
        assert kwargs['max_redirects'] == 0
        self.fetched = True
        return self.response
    def fulfill(self, **kwargs): self.fulfilled = True
    def abort(self): self.aborted = True


def capture_context(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(pdf_capture.time, 'monotonic', lambda: clock[0])
    context = SimpleNamespace(pages=[],handler=None,removed=False)
    page = SimpleNamespace(context=context,wait_for_timeout=lambda ms: clock.__setitem__(0,clock[0]+ms/1000))
    page.opener = lambda: None
    context.pages = [page]
    context.route = lambda pattern,handler: setattr(context,'handler',handler)
    def unroute(pattern,handler):
        assert handler is context.handler
        context.removed = True
    context.unroute = unroute
    return page,context


def test_pdf_capture_fetches_only_its_document_and_closes_only_new_owned_popups(monkeypatch):
    page,ctx = capture_context(monkeypatch)
    old = SimpleNamespace(opener=lambda: page,close=lambda: pytest.fail('must retain an existing tab'))
    ctx.pages.append(old)
    closed=[]
    other,document=Route('payment'),Route()
    def click():
        ctx.handler(other)
        ctx.handler(document)
        ctx.pages.append(SimpleNamespace(opener=lambda: page,close=lambda: closed.append('pdf')))
    result=pdf_capture.capture_pdf(page,click,matches_request=lambda request: request.identity=='document',timeout_seconds=1)
    assert result.content == b'%PDF-1.7\ncontent'
    assert other.continued and not other.fetched
    assert document.fetched and document.fulfilled and not document.aborted
    assert closed == ['pdf'] and ctx.removed


@pytest.mark.parametrize('status,body',[(403,b'%PDF-1.7'),(200,b'login page')])
def test_pdf_capture_reports_server_failures_without_archiving_html(monkeypatch,status,body):
    page,ctx=capture_context(monkeypatch)
    document=Route(status=status,content=body)
    with pytest.raises(RuntimeError,match='PDF'):
        pdf_capture.capture_pdf(page,lambda:ctx.handler(document),matches_request=lambda _:True,timeout_seconds=1)
    assert document.aborted and ctx.removed


def test_pdf_capture_times_out_and_removes_its_handler(monkeypatch):
    page,ctx=capture_context(monkeypatch)
    with pytest.raises(TimeoutError):
        pdf_capture.capture_pdf(page,lambda:None,matches_request=lambda _:True,timeout_seconds=1)
    assert ctx.removed
