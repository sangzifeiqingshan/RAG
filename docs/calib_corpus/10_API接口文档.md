# 星澜设备云开放接口文档

版本：v2.3
更新日期：2026年3月1日
适用产品：智能门锁、网关、摄像头

## 一、概述

星澜设备云开放接口面向企业客户与集成商，提供设备管理、状态查询、事件订阅与远程控制能力。接口采用 REST 风格，请求与响应均为 JSON 格式，字符编码统一为 UTF-8。

生产环境基础地址：https://api.xinglan.example.com/v2
测试环境基础地址：https://api-sandbox.xinglan.example.com/v2

## 二、鉴权

所有接口均需在请求头中携带访问令牌。令牌通过客户端凭证模式获取，有效期为 7200 秒，过期后需重新获取。

请求头格式：
Authorization: Bearer {access_token}

获取令牌接口：POST /oauth/token，请求体包含 grant_type、client_id、client_secret 三个字段。grant_type 固定为 client_credentials。

令牌失效时返回 401 状态码，错误码为 TOKEN_EXPIRED。客户端应在收到 401 后重新获取令牌并重试一次，不得无限重试。

## 三、限流

接口按客户端维度限流，默认限额为每秒 100 次请求（100 QPS），单日累计不超过 500 万次。限流窗口按秒滑动计算。

超出限额时返回 429 状态码，响应头中携带 Retry-After 字段，单位为秒。客户端应遵循 Retry-After 指定的时间退避，禁止立即重试。

批量查询接口单独限流，限额为每秒 10 次，单次请求最多查询 200 台设备。

## 四、错误码

| 错误码 | HTTP 状态 | 含义 |
| --- | --- | --- |
| INVALID_PARAM | 400 | 请求参数缺失或格式错误 |
| DEVICE_NOT_FOUND | 404 | 设备不存在或不属于该账号 |
| TOKEN_EXPIRED | 401 | 访问令牌已过期 |
| PERMISSION_DENIED | 403 | 无权操作该设备 |
| RATE_LIMITED | 429 | 超出调用频率限制 |
| DEVICE_OFFLINE | 409 | 设备离线，指令无法下发 |
| INTERNAL_ERROR | 500 | 服务端内部错误 |

服务端返回 5xx 错误时，客户端可按指数退避重试，最多重试 3 次，初始间隔 1 秒。

## 五、设备查询

GET /devices/{device_id}

返回设备基础信息，包括设备序列号、型号、固件版本、在线状态、电池电量、绑定时间、所属空间。

响应示例字段说明：online 为布尔值，表示设备是否在线；battery 为整数，取值 0 至 100，门锁类设备返回电量百分比，常供电设备返回 null；firmware 为固件版本号，格式为主版本.次版本.修订号。

## 六、设备列表

GET /devices?page=1&size=50&space_id={space_id}

分页查询账号下的设备。page 从 1 开始，size 取值 1 至 200，默认 50。返回结果包含 total 与 items 两个字段。

## 七、远程开锁

POST /devices/{device_id}/actions/unlock

请求体包含 action 与 request_id 两个字段。action 固定为 unlock，request_id 为客户端生成的幂等标识，长度 32 位以内，重复提交相同 request_id 时服务端返回首次结果，不会重复执行。

远程开锁为异步指令，接口返回 202 状态码，表示指令已受理。实际执行结果通过事件订阅推送，或在 5 秒后查询指令状态接口获取。

设备离线时返回 409，错误码 DEVICE_OFFLINE。离线指令不支持缓存下发。

## 八、开锁记录

GET /devices/{device_id}/records?start={ts}&end={ts}

查询指定时间范围内的开锁记录。start 与 end 为 Unix 时间戳，单位为秒，时间跨度不得超过 31 天。返回记录包含开锁时间、开锁方式、操作人标识与结果。

开锁方式取值：fingerprint（指纹）、password（密码）、card（刷卡）、key（机械钥匙）、app（App 远程）、face（人脸）。

## 九、事件订阅

POST /subscriptions

订阅设备事件。请求体包含 callback_url、events 两个字段。events 为事件类型数组，支持 device.online、device.offline、device.unlock、device.alarm、device.low_battery 五种。

回调采用 HTTP POST，请求体为 JSON，签名放在 X-XL-Signature 请求头中，签名算法为 HMAC-SHA256，密钥为订阅时返回的 secret。

回调超时时间为 5 秒。回调失败时服务端按 1 秒、5 秒、30 秒、5 分钟、30 分钟五次重试，全部失败后停止推送并记录日志。

## 十、固件升级

POST /devices/{device_id}/firmware

下发固件升级任务。请求体包含 firmware_id 与 strategy 两个字段。strategy 取值 immediate 或 scheduled，scheduled 需额外提供 execute_at 字段。

升级任务下发后不可撤销。设备在升级过程中会短暂离线，门锁类设备升级耗时约 3 至 5 分钟。

## 十一、SDK 与示例

官方提供 REST 接口的 HTTP 调用示例，覆盖 Java、Python、Go、Node.js 四种语言的请求签名与错误处理范例。示例代码托管在开发者中心，随接口版本同步更新。

## 十二、变更记录

v2.3 新增设备批量查询接口，新增低电量事件类型，调整限流窗口计算方式。
v2.2 新增固件升级接口，新增人脸开锁方式取值。
v2.1 支持空间维度设备列表查询。
