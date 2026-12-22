"""One bounded capability check for a new executable proposal.

A planning probe provides feedback on feasibility. It never becomes a case,
approval, or scoring reference. A change of decision always gets new probes.
"""

from app.authoring import examples, images, native, prompts, verification
from app.authoring.corrections import PlanParts
from app.exam_flow.types import digest

INSTRUCTION = r"""
对可执行的仓库理解/代码审阅方案，顶层另交 run_python，选一项最需核实的关键行为：
"run_python":{"q2":{"python":"import example\nprint(example.convert('3'))"}}
题号换成真实提纲编号，只试一个有代表性的短例子，别写另外几问的代码。平台会在隔离环境实际执行，失败时只需修正对应程序。必须调用授权仓库公开接口，打印 1 至 4 个源自仓库的基础值或类型名，不打印对象、常量、标签或参考答案。预期报错的表达式直接放在 print 内。不要依赖真实等待、私有属性、文件或网络。仅静态审阅或编程题不交 run_python。
"""


def enabled(data):
    scope = data.get("scope") or {}
    return bool(
        data.get("probe_protocol") in native.PROTOCOLS
        and not data.get(
            "proposal"
        )  # Existing approval regrouping cannot change its inputs.
        and data["kind"] in ("auto", "repository_understanding", "code_review")
        and scope.get("preflight", {}).get("level") == "supported"
        and examples.modules(scope["files"])
    )


class Plan:
    def __init__(self, agent):
        self.agent = agent
        self.data = agent.inputs.data
        self.files = agent.inputs.files
        self.enabled = enabled(self.data)
        self.receipt = None
        self.image = None

    def prompt(self):
        prompt = prompts.plan_prompt(
            self.data, self.agent.inputs.checkpoint.get("feedback_for_revision")
        )
        if self.enabled:
            prompt += INSTRUCTION
        return prompt

    def validate(self, row):
        sample = (
            row.pop("run_python", None)
            if self.enabled and isinstance(row, dict)
            else None
        )
        plan = prompts.plan(self.data, self.files, row, online=True)
        numbers = plan.get("check_questions") or ()
        if not self.enabled or not numbers:
            return plan
        try:
            if not isinstance(sample, dict) or len(sample) != 1:
                raise ValueError(
                    "请对一个可执行考点提供 run_python 对象，键为对应的 q 编号"
                )
            key, body = next(iter(sample.items()))
            if key not in {f"q{i}" for i in numbers}:
                raise ValueError("试跑题号应属于可执行提纲")
            if isinstance(body, dict) and set(body) == {"python"}:
                body = body["python"]
            probe = native.PythonProbe(
                key=key + "_explore",
                name="方案试跑",
                protocol=native.CURRENT,
                python=native.normalize_generated(body, protocol=native.CURRENT),
            )
            if len(probe.syntax(self.files)[2]) > 4:
                raise ValueError("只试一个例子，最多四个输出")
            if not self.image:
                self.image = examples.sandbox_image(self.agent)
            self.agent.lease.step("explore", sample_index=probe.key)
            case = verification.measure_probe(
                probe,
                self.files,
                self.image,
                self.agent.cfg.docker_url,
                self.agent.lease.check,
            )
        except ValueError as exc:
            raise PlanParts(
                {
                    "run_python": prompts.contract_error(exc)[:420]
                    + "。只交 run_python 字段，保留方案，修正关键调用。"
                }
            ) from None
        self.receipt = dict(
            question=key,
            program=digest(probe.model_dump()),
            observations=digest(case.expected),
            source=digest(self.agent.source),
            driver=digest(native.driver(probe)),
            binding=images.image_binding(
                self.image,
                self.agent.cfg.base,
                self.files,
                self.data["scope"]["writable"],
            ),
        )
        return plan
