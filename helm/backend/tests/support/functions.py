"""可在隔离运行时执行的退款求和函数和输入样例。"""


def schema(fields):
    return {"type":"object","properties":fields,"required":list(fields)}
INPUTS=schema({"rows":{"type":"array","items":schema({"eligible":{"type":"boolean"},"amount":{"type":"integer"}})}})
OUTPUTS=schema({"amount":{"type":"integer"}})
ROWS=[{"eligible":True,"amount":20},{"eligible":True,"amount":30},{"eligible":False,"amount":10}]
DRAFT={"name":"退款求和","code":"import pandas as pd\ndef main(inputs):\n    rows=pd.DataFrame(inputs['rows'])\n    total=rows.loc[rows['eligible'],'amount'].sum()\n    return {'amount':int(total)}","inputSchema":INPUTS,"outputSchema":OUTPUTS}
