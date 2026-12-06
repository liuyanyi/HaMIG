"""Private CUDA worker. The controller starts a fresh interpreter per process."""
import json
import sys
import traceback

MIB = 1024 ** 2


def reply(**fields):
    print(json.dumps(fields), flush=True)


def main():
    import torch

    cuda = torch.cuda
    cuda.init()
    uuid = str(cuda.get_device_properties(0).uuid)
    free, total = cuda.mem_get_info(0)
    reply(uuid=uuid, total=total, free=free, torch=str(torch.__version__),
          cuda=torch.version.cuda)
    held = []
    for line in sys.stdin:
        size = int(line)
        try:
            held.append(torch.empty(size * MIB, dtype=torch.uint8, device="cuda:0"))
            cuda.synchronize()
        except torch.cuda.OutOfMemoryError as error:
            reply(result="oom", message=str(error))
        else:
            reply(result="allocated", held_mib=sum(x.numel() for x in held) // MIB)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
