"""Closed Python subset for a single pure grading function."""
import ast


class InvalidPatch(ValueError):
    pass


NODES = (
    ast.Module, ast.FunctionDef, ast.arguments, ast.arg, ast.Return, ast.Assign, ast.If,
    ast.IfExp, ast.Call, ast.Name, ast.Load, ast.Store, ast.Constant, ast.Compare,
    ast.Eq, ast.NotEq, ast.In, ast.NotIn, ast.Gt, ast.GtE, ast.Lt, ast.LtE, ast.Is,
    ast.IsNot, ast.UnaryOp, ast.Not, ast.BoolOp, ast.And, ast.Or, ast.Tuple, ast.List,
    ast.GeneratorExp, ast.ListComp, ast.comprehension, ast.Attribute, ast.JoinedStr,
    ast.FormattedValue, ast.Subscript, ast.Slice,
)
BUILTINS = {"isinstance":isinstance,"dict":dict,"list":list,"str":str,"any":any,
            "all":all,"sorted":sorted,"len":len}
METHODS = {"get","count","join","fromkeys"}


def validate(source):
    if not isinstance(source,str) or len(source)>3600:
        raise InvalidPatch("Функция должна содержать не более 3600 символов.")
    try:
        tree=ast.parse(source)
    except (SyntaxError,ValueError,RecursionError) as exc:
        raise InvalidPatch("Синтаксис кандидата некорректен.") from exc
    if len(tree.body)!=1 or not isinstance(tree.body[0],ast.FunctionDef):
        raise InvalidPatch("Допустима только одна функция grade(expected, answer).")
    func=tree.body[0]
    a=func.args
    if (func.name!="grade" or func.decorator_list or func.returns or func.type_params or
        [arg.arg for arg in a.args]!=["expected","answer"] or any(arg.annotation for arg in a.args)
        or a.defaults or a.kwonlyargs or a.posonlyargs or a.vararg or a.kwarg):
        raise InvalidPatch("Сигнатура должна быть grade(expected, answer) без декораторов и аннотаций.")
    nodes=list(ast.walk(tree))
    if len(nodes)>380:
        raise InvalidPatch("Превышен лимит сложности AST.")
    for n in nodes:
        if not isinstance(n,NODES) or isinstance(n,ast.FunctionDef) and n is not func:
            raise InvalidPatch(f"Конструкция {type(n).__name__} запрещена.")
        if isinstance(n,ast.Name) and (n.id.startswith("_") or isinstance(n.ctx,ast.Store) and n.id in BUILTINS):
            raise InvalidPatch("Закрытое имя или переопределение встроенной функции.")
        if isinstance(n,ast.Call):
            target=n.func
            if not (isinstance(target,ast.Name) and target.id in BUILTINS
                    or isinstance(target,ast.Attribute) and target.attr in METHODS):
                raise InvalidPatch("Разрешены только встроенные операции над входными данными.")
        if isinstance(n,ast.Attribute) and n.attr not in METHODS:
            raise InvalidPatch("Доступ к атрибуту запрещён.")
        if isinstance(n,ast.Constant) and (type(n.value) not in (str,int,bool,type(None)) or
            type(n.value) is str and len(n.value)>600 or type(n.value) is int and not 0<=n.value<=100):
            raise InvalidPatch("Недопустимая константа.")
        if isinstance(n,ast.FormattedValue) and n.format_spec is not None:
            raise InvalidPatch("Динамические спецификаторы формата запрещены.")
    return tree
