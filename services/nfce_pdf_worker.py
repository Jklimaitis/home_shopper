"""Worker descartável do PDF: sem credenciais herdadas, custo nativo limitado.

Não é sandbox de sistema de arquivos/rede. O orçamento reduz CPU/memória/tempo;
o usuário do SO continua sendo o do serviço. Entrada/saída vivem só em pipes.
"""
import json
import sys


def _resource_limits() -> None:
    # Implantação suportada: Linux/WSL. Falhar fechado onde não há limites POSIX.
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CPU, (4, 4))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))


def main() -> int:
    try:
        _resource_limits()
        from dataclasses import asdict
        from services.nfce_pdf import MAX_PDF_BYTES, NfcePdfError, _parse_nfce_pdf_in_process
        data = sys.stdin.buffer.read(MAX_PDF_BYTES + 1)
        try:
            result = asdict(_parse_nfce_pdf_in_process(data))
        except NfcePdfError as exc:
            result = {"error": str(exc)}
        except (MemoryError, RuntimeError):
            result = {"error": "PDF excedeu o orçamento de leitura"}
        print(json.dumps(result, ensure_ascii=True))
        return 0
    except Exception:
        # Sem traceback, payload, caminhos ou ambiente na saída do worker.
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
