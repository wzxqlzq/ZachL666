# 海龟-多标的 V8.1（2026-10-04）
# 基于用户提供的 strategies/海龟-多标的-V8.0.py；后续直接编辑本文件。
# 默认做多、关闭做空；已有空头手工份数只允许负整数，填 0 自动恢复。
# 单标的每个方向最多 4 层；total_long / total_short 对应的市场上限各为 10 层。
# 首次建仓计 1 层，同一标的最多再加仓 3 次；多空方向分别占用各自额度。
# 下单返回订单 ID 后更新多空状态；完整成交状态机继续暂缓。
# 2026-10-04 修订：空仓延后到行情回调准备 ATR/通道；准备失败时逐标的重试。
# 2026-10-04 修订：先查持仓数量；明确为零时不调用会报无数据的方向接口。
# 2026-10-04 修订：下单仅使用 SELL/BUY，客户端按实际持仓转换为卖空/买回。
# 2026-10-04 修订：非零手工份数必须与实际方向一致，多头为正、空头为负。
# 2026-10-04 整理：多空共用启动份数、参考价校验和门槛恢复流程。
# 2026-10-04 修订：多空填 0 均按成交订单笔数自动计数，不核对持仓股数。
# 2026-10-04 旧规则：多空分别最多 5 份；现已被下方两级层数限制替代。
# 2026-10-05 整理：多空交易共用提交检查，四个入口统一返回 True/False。
# 开仓/加仓先检查容量，平仓取得订单 ID 后才清状态；失败保留状态继续重试。
# 2026-10-14 P1.1：每份数量按风险预算 / (stop_input * ATR) 计算。
# 基础风险为净资产的 1%，lever_input 是该风险的倍数，不是券商杠杆设置。
# 默认 stop_input=2、lever_input=1 时，计划数量为旧公式的一半。
# 2026-11-02 修订：单标的每方向 4 层、本策略同市场每方向 10 层，两级均须满足。
# 启动时照实恢复已有层数，超限只暂停新增；保留已有持仓的退出管理。
# 2026-11-02 P2.3：按已核对的拆合股事件换算 stop/next，记录价格基准日期。
# 移除止损清零/设极大值；现金分红等非纯比例调整仍待处理，事件表须维护。
# V8.1 新增方法的阅读顺序：
# 1. get_position_state：确认账户中到底有没有持仓、是什么方向。
# 2. is_positive_number：过滤无效数值，供数量、ATR、参考价检查复用。
# 3. refresh_total_units：分别统计多头、空头占用，直接更新两个方向的计数。
# 4. prepare_daily_data：行情就绪后一次性更新通道和 ATR。
# 5. iter_filled_orders / get_initial_buy_count：有限查询成交记录并恢复多空份数。
# 6. add_long / cancel_long / add_short / cancel_short：对称的多空交易流程。
# 7. can_add_unit：多空共用的单标的、市场两级层数检查。
# 8. sync_corporate_actions：每日准备时统一价格口径，只调整保存的价格门槛。
# get_initial_buy_count 统一处理手工份数和自动计数；get_initial_reference_price
# 取得参考价，主循环统一计算多空止损和加仓线。
# 注意区分“无持仓/NONE”与“空头持仓/SHORT”：后者是已经卖空的持仓。

# v4.0: 2025-6-2
# 新增了根据当前持仓和历史交易计算buy_count 和 trigger_price
# 把加仓减仓的逻辑放在count计算之前，避免交易失败，count缺变化了
# 把美股和港股的差异提取出来

# v5.0: 2025-6-8
# buy_count 现在是根据最后一笔卖单之后的买单来计算，避免因为盈利导致par变化计算不准

# v6.0: 2025-6-10
# 根据标的自动计算是美股还是港股
# 由于存在手动操作，buy_count 支持初始化的input，初始化的值覆盖计算的值

# v6.1: 2025-8-18
# 修改日志打印，删除部分不需要的日志
# 修改时间计算方式，两次触发时间间隔小于10分钟算作重复触发

# v7.0:2025-11-30
# 适配最新版富途牛牛

# v8.0:2026-1-2
# 不必要的初始化值设为None
# 入场判断, 在next = None 时不入场
# 针对美股进行是否可以交易判断(美股现在24小时可以触发, 部分时间我无交易权限)
# v8.1:2026-10-04
# 修复空头变量访问、回补函数参数、EMA 空头排列。
# 卖空/回补提交使用 SELL/BUY，多空各自有独立的份数上限。
# 多空自动恢复份数，非零手工值可覆盖；历史查询最多 182 天/7 批。
class Strategy(StrategyBase):

    # 初始化函数
    def initialize(self):
        declare_strategy_type(AlgoStrategyType.SECURITY)
        self.trigger_symbols()
        self.custom_indicator()
        self.global_variables()

    # 定义运行标的
    def trigger_symbols(self):
        print("tigger symbol start")
        self.symbol1 = declare_trig_symbol()
        self.symbol2 = declare_trig_symbol()
        self.symbol3 = declare_trig_symbol()
        self.symbol4 = declare_trig_symbol()

        # self.symbol5 = declare_trig_symbol()
        self.symbols = {}
        self.symbols[get_symbol_code(self.symbol1)] = {}
        self.symbols[get_symbol_code(self.symbol2)] = {}
        self.symbols[get_symbol_code(self.symbol3)] = {}
        self.symbols[get_symbol_code(self.symbol4)] = {}

        print("tiger symbol end - ", self.symbols)

    # 定义全局变量
    def global_variables(self):
        from datetime import datetime, timedelta

        # 奇怪的逻辑, show_variable 必须紧跟在 global_variables 之后,所以就放这里了
        self.stop_input = show_variable(2.0, GlobalType.FLOAT)
        self.pyramid_input = show_variable(0.5, GlobalType.FLOAT)
        self.enter_input = show_variable(20, GlobalType.INT)
        self.exit_input = show_variable(10, GlobalType.INT)
        self.exit_param_input = show_variable(1.2,GlobalType.FLOAT)
        # 沿用原参数名：1 表示每份基础风险 1%，2 表示每份风险 2%。
        # 这里只改变计划股数，不设置券商融资杠杆，也不限制整个组合的风险。
        self.lever_input = show_variable(1, GlobalType.FLOAT)
        # 首次建仓也计 1 层：单标的多头/空头分别最多 4 层，即最多加仓 3 次。
        self.max_symbol_units_input = show_variable(4, GlobalType.INT)
        # 统计本策略全部运行标的；市场多头/空头分别最多 10 层，互不占用额度。
        self.max_market_units_input = show_variable(10, GlobalType.INT)
        self.ema_input = show_variable(89, GlobalType.INT)
        self.ema_alignment_input = show_variable(False, GlobalType.BOOL)
        self.atr_input = show_variable(14, GlobalType.INT)
        self.volume_parma_input = show_variable(0,GlobalType.FLOAT)
        self.need_long_input = show_variable(True, GlobalType.BOOL)
        self.need_short_input = show_variable(False,GlobalType.BOOL)
        self.need_multi_step_input = show_variable(False, GlobalType.BOOL)
        # 0 自动恢复份数；非零手工值按实际方向填写：多头正整数，空头负整数。
        self.symbol1_buy_count_input = show_variable(0,GlobalType.INT)
        self.symbol2_buy_count_input = show_variable(0,GlobalType.INT)
        self.symbol3_buy_count_input = show_variable(0,GlobalType.INT)
        self.symbol4_buy_count_input = show_variable(0,GlobalType.INT)

        # 止损距离既用于恢复门槛，也用于计算计划股数，必须是有效正数。
        # 提前拒绝 0、负数、NaN 等输入，避免已有持仓恢复出无效止损线。
        if not self.is_positive_number(self.stop_input):
            raise ValueError(f"stop_input 必须为有效正数，实际为 {self.stop_input}")
        for name, limit in (("单标的层数上限", self.max_symbol_units_input),
                            ("市场单方向层数上限", self.max_market_units_input)):
            if not self.is_integer_number(limit) or limit <= 0:
                raise ValueError(f"{name}必须为正整数，实际为 {limit}")

        # 获取市场类型
        def get_market_type():
            first_symbol_name = next(iter(self.symbols))
            first_symbol = Contract(first_symbol_name)
            print(f"查询市场类型，第一个标的是{first_symbol}")
            if first_symbol is None:
                print("symbols 列表为空")
                raise Exception("symbols 列表为空")
            market_type = get_symbol_market(first_symbol)
            print(f"查询市场类型，第一个标的类型是{market_type}")
            for symbol in self.symbols:
                if get_symbol_market(Contract(symbol)) != market_type:
                    print(f"标的 {symbol} 与市场类型 {market_type} 不一致")
                    raise Exception(f"标的 {symbol} 与市场类型 {market_type} 不一致")

            return market_type

        # 根据市场类型初始化数据
        def init_data(market_type):
            self.market_type = market_type
            if market_type == Market.US:
                symbol = Contract("US.AAPL")
                self.time_zone = TimeZone.ET
                self.currency = Currency.USD
            elif market_type == Market.HK:
                symbol = Contract("HK.00700")
                self.time_zone = TimeZone.CCT
                self.currency = Currency.HKD
            else:
                raise Exception("不支持的市场")
            try: #需要先调用一次，不然后面使用的时候查不到数据。可能是回测特有的问题
                bar_high(symbol, BarType.D1, 500)
                bar_low(symbol, BarType.D1, 500)
                atr_atr(symbol,14, BarType.D1, 1)
            except APIException as ex:
                print("init data error ", ex)

        # 多空共用的历史查询：每次给出一个去重后的全部成交订单 ID。
        # yield 会逐个返回订单；调用方找到所需记录后，可提前结束查询。
        # 每批 30 天，最多 7 批、182 天；空历史也会结束，避免启动无限查询。
        # 只读 FILLED_ALL；部分成交后撤单等记录暂不用于自动恢复。
        def iter_filled_orders(symbol):
            time_end = device_time(self.time_zone)
            time_start = time_end - timedelta(days=182)
            cur_end = time_end
            seen = set()
            # 从最近向过去查，每批 30 天；7 批最多覆盖 182 天，查不到也能结束。
            # request_orderid 按提交时间倒序返回，不按成交完成时间排序。
            for batch in range(7):
                # 最后一批缩到 182 天边界，不继续查更早历史。
                # 牛牛全局 max 是数值接口，不能用于 datetime，所以用普通比较。
                cur_start = cur_end - timedelta(days=30)
                if cur_start < time_start:
                    cur_start = time_start
                print(f"{symbol} - 查询成交历史：{cur_start:%Y-%m-%d} 到 {cur_end:%Y-%m-%d}")
                order_ids = request_orderid(
                    symbol=symbol, status=["FILLED_ALL"],
                    start=cur_start.strftime('%Y-%m-%d'),
                    end=cur_end.strftime('%Y-%m-%d'))
                for order_id in order_ids or []:
                    # 查询接口按日期传参，相邻批次可能包含同一天；去重避免重复处理。
                    if order_id in seen:
                        continue
                    seen.add(order_id)
                    yield order_id
                if cur_start == time_start:
                    break
                cur_end = cur_start

        # 历史订单识别与下单提交都只使用 BUY/SELL，实际持仓方向决定两者的含义。
        # 多头：BUY 开仓/加仓，SELL 退出；空头：SELL 开仓/加仓，BUY 回补。
        # 自动计数只统计订单笔数，不能识别手工交易归属。
        def get_order_directions(side):
            # 依次返回入场方向、退出方向，每个方向都是单独的枚举值。
            if side == PositionSide.LONG:
                return OrderSide.BUY, OrderSide.SELL
            return OrderSide.SELL, OrderSide.BUY

        # 最近提交且已全部成交的同方向开仓/加仓单，用于恢复参考价。
        # 返回的是订单 ID，不是最初建仓单，也不保证还原停机前的理论门槛。
        def get_latest_filled_order(symbol, side):
            entry_side, _ = get_order_directions(side)
            for order_id in iter_filled_orders(symbol):
                if order_side(order_id) == entry_side:
                    return order_id
            return None

        # 多空共用的启动份数计算，返回带方向的整数；不下单、不修改标的状态。
        # side 来自外层账户查询，manual_count 来自对应标的的手工参数。
        # LONG 只接受正整数，SHORT 只接受负整数；符号与实际方向不匹配时报错。
        # 两边填 0 都从历史成交单自动计数，非零手工值覆盖自动计数结果。
        def get_initial_buy_count(symbol, side, manual_count):
            # 第一步：先校验手工参数，避免非法输入触发不必要的历史查询。
            if not self.is_integer_number(manual_count):
                raise Exception("手工 buy_count 份数必须为有限整数，不能填写小数或布尔值")
            manual_count = int(manual_count)
            # 填 0 自动恢复；非零手工份数必须与账户中的实际持仓方向一致。
            if side == PositionSide.LONG and manual_count < 0:
                raise Exception("实际持仓为 LONG，手工 buy_count 不能为负数，方向不匹配")
            if side == PositionSide.SHORT and manual_count > 0:
                raise Exception("实际持仓为 SHORT，手工 buy_count 不能为正数，方向不匹配")

            # 第二步：非零值是手工覆盖；填 0 才需要查询成交记录并自动计数。
            if manual_count != 0:
                count = abs(manual_count)
            else:
                entry_side, exit_side = get_order_directions(side)
                count = 0
                # 从新到旧，每笔同方向开仓/加仓的全部成交单计一份。
                # 遇到退出单停止，避免把上一轮的入场单计入当前份数。
                # 例如空头「加空、开空、上一轮买回」计两份，最后统一记为 -2。
                for order_id in iter_filled_orders(symbol):
                    order_direction = order_side(order_id)
                    if order_direction == exit_side:
                        print(f"{symbol} - 自动计数遇到退出单：{order_id}")
                        break
                    if order_direction != entry_side:
                        continue
                    count += 1
                if count <= 0:
                    raise Exception("最近 182 天内未找到有效的开仓/加仓成交记录，无法自动恢复份数")
                print(f"{symbol} - 自动恢复 {count} 份，按全部成交的入场订单笔数计数")

            # 第三步：手工和自动结果都是正整数，再按实际方向统一附上正负号。
            return -count if side == PositionSide.SHORT else count

        # 多空共用参考价入口，返回有效正数；只在确有持仓时调用。
        # 方向不同仅决定查询哪类订单，后面的缺失检查与均价检查共用。
        # 两方向的参考价查询共用 182 天/7 批的边界。
        # 返回的是恢复用参考均价，不代表精确还原停机前的门槛。
        def get_initial_reference_price(symbol, side):
            order_id = get_latest_filled_order(symbol, side)
            if order_id is None:
                raise Exception(f"最近 182 天内未找到 {side} 全部成交的开仓/加仓参考订单")
            price = order_filled_avg_price(order_id)
            if not self.is_positive_number(price):
                raise Exception(f"参考成交均价无效：{price}")
            # 历史成交均价可能仍属于拆股前口径，不能直接与当前 ATR 混用。
            return self.adjust_reference_order_price(symbol, order_id, price)

        ###############################
        # global_variables(self) 逻辑从这里开始
        ###############################
        market_type = get_market_type()

        print("global start v6.1, market =" + market_type)

        init_data(market_type)
        self.corporate_actions = self.get_corporate_actions()
        startup_price_day = device_time(self.time_zone).strftime('%Y-%m-%d')

        self.total_long = 0
        self.total_short = 0
        self.current_time = 0
        self.current_day = 0
        self.ATR = "atr"
        self.STOP_PRICE = "stop"
        self.NEXT_PRICE = "next"
        self.PAR = "par"
        self.HIGH_STACK = "high_stack"
        self.LOW_STACK = "low_stack"
        self.LONG_ENTER = "long_enter"
        self.LONG_EXIT ="long_exit"
        self.SHORT_ENTER = "short_enter"
        self.SHORT_EXIT = "short_exit"
        self.BUY_COUNT = 'buy_count'

        # 启动时逐标的恢复：账户持仓决定方向，手工份数只描述加仓层数。
        # 买过两份多仓记 +2，卖空两份记 -2；实际股数由持仓接口单独查询。
        for i in range(1, len(self.symbols) + 1):
            symbol = getattr(self, f"symbol{i}")
            symbol_dict = self.symbols[get_symbol_code(symbol)]
            if get_symbol_code(symbol) not in self.corporate_actions:
                print(f"{symbol} - 未内置拆合股事件数据，须先核对并补充事件表；"
                      "当前不保证该标的公司行动的价格口径同步")
            try:
                side, _ = self.get_position_state(symbol)
                # 无持仓的共同初始状态：0 份，没有止损/加仓线，ATR 留待行情准备。
                buy_count = 0
                stop_price = None
                next_price = None
                # 回测 initialize 时历史指标可能尚未可用；无持仓无需立即读 ATR。
                # 已有持仓则必须拿到 ATR 才能恢复止损/加仓线，失败时不能盲目接管。
                atr = None
                if side != PositionSide.NONE:
                    atr = atr_atr(symbol, self.atr_input, BarType.K_DAY, 2)
                    if not self.is_positive_number(atr):
                        raise Exception(f"已有持仓，ATR 必须为有效正数，实际为 {atr}")
                    # 有持仓时，多空都按同样三步恢复：份数 -> 参考价 -> 门槛。
                    manual_count = getattr(self, f"symbol{i}_buy_count_input")
                    buy_count = get_initial_buy_count(symbol, side, manual_count)
                    trigger_price = get_initial_reference_price(symbol, side)
                    # 用 +1/-1 表示实际方向，只改变价格移动方向，不改变股数。
                    # 多头：止损=参考价-距离，加仓=参考价+距离。
                    # 空头：止损=参考价+距离，加仓=参考价-距离。
                    # STOP/NEXT 都是策略判断线，并没有在券商处挂出止损或加仓单。
                    direction = 1 if side == PositionSide.LONG else -1
                    stop_price = trigger_price - direction * self.stop_input * atr
                    next_price = trigger_price + direction * self.pyramid_input * atr
            except Exception as ex:
                print(f"{symbol} - 启动恢复失败：{ex}")
                raise Exception(f"{symbol} - 启动恢复失败：{ex}") from ex

            symbol_dict[self.BUY_COUNT] = buy_count
            self.refresh_total_units()
            symbol_dict[self.ATR] = atr
            # 所有恢复数据成功取得后才写入该标的；无持仓时门槛保留 None。
            symbol_dict[self.STOP_PRICE] = stop_price
            symbol_dict[self.NEXT_PRICE] = next_price
            # 恢复参考价已统一到启动当日口径；以后只处理晚于此日的事件。
            symbol_dict['price_basis_day'] = startup_price_day
            symbol_dict[self.PAR] = None
            symbol_dict[self.LONG_ENTER] = None
            symbol_dict[self.LONG_EXIT] = None
            symbol_dict[self.SHORT_ENTER] = None
            symbol_dict[self.SHORT_EXIT] = None
            # None 表示通道/ATR 尚未完成日度准备；由行情回调尝试准备并重试。
            symbol_dict['prepared_day'] = None
            print(str.format("{} - 初始化结束 : {}", symbol, symbol_dict))

        # 恢复的是已有持仓事实，不能为了符合新上限而截断份数或中断持仓管理。
        # 超限仅记录提示；后续 can_add_unit 会拦截新增，退出分支仍继续工作。
        for symbol_name, state in self.symbols.items():
            units = abs(state[self.BUY_COUNT])
            if units > self.max_symbol_units_input:
                print(f"{symbol_name} - 启动恢复已有 {units} 层，超过单标的上限 "
                      f"{self.max_symbol_units_input}；暂停该标的新增，继续管理退出")
        for direction, units in (("多头", self.total_long), ("空头", self.total_short)):
            if units > self.max_market_units_input:
                print(f"市场{direction}启动恢复已有 {units} 层，超过上限 "
                      f"{self.max_market_units_input}；暂停该方向新增，继续管理退出")
        print(f"层数限制：单标的每方向 {self.max_symbol_units_input} 层；"
              f"市场每方向 {self.max_market_units_input} 层；"
              f"当前多头 {self.total_long} 层、空头 {self.total_short} 层；首仓计 1 层")
        print("global end ")
        pass

    # 判断接口返回值能否作为有效正数使用；返回 True/False，不修改状态。
    # 用于股数、ATR、可交易数量、参考价格等检查；这里只检查数值，
    # 是否为整数由需要整数的调用处另行检查，例如手工份数。
    # 特别排除 bool：Python 中 True 也是 int，但不能把它当成 1 股或 1 份。
    # 排除 NaN/无穷大：它们可能让比较条件失效，或产生无法提交的数量。
    def is_positive_number(self, value):
        import math
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(value) and value > 0)

    # 判断手工份数是否为有效整数，返回 True/False，不修改状态。
    # 接受 -2、0、2 和 2.0；这里只检查数值，是否允许负数/0 由持仓方向决定。
    def is_integer_number(self, value):
        import math
        # 第一步：必须是数字，排除字符串、None 和 Python 视为整数的 bool。
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False
        # 第二步：排除 NaN 和无穷大，避免下一步 int() 转换报错。
        if not math.isfinite(value):
            return False
        # 第三步：转为整数后数值不能变化。2.0 等于 2，2.5 不等于 2。
        return int(value) == value

    # 计算一次开仓/加仓所需的计划股数；多头和空头使用同一公式。
    # 风险预算 = 账户净资产 * 1% * lever_input。
    # 每股理论止损距离 = stop_input * ATR，股数 = 风险预算 / 每股止损距离。
    # 例如净资产 100000、lever=1、stop=2、ATR=2：预算 1000，距离 4，股数 250。
    # 这里按港美股票的每股价格损益计算，不扩展到期货/期权的合约乘数。
    # 返回正的浮点股数，由下单接口向下调整到可交易数量；不在这里提交订单。
    # 无效数据或净资产查询失败时返回 0，仅阻止新增仓位，不清空持仓管理记录。
    # 该预算以理论门槛为参考，不能保证跳空、滑点或延迟退出后的实际亏损。
    def get_unit_qty(self, symbol, atr):
        # 复用有效正数校验，避免非法分母和风险预算进入后续计算。
        for name, value in (("ATR", atr), ("止损倍数", self.stop_input),
                            ("风险倍数", self.lever_input)):
            if not self.is_positive_number(value):
                print(f"{symbol} - 跳过新增仓位：{name}无效 {value}")
                return 0
        try:
            asset = net_asset(currency=self.currency)
        except (APIException, ValueError) as ex:
            print(f"{symbol} - 净资产查询失败，不新增仓位，保留退出检查：{ex}")
            return 0
        if not self.is_positive_number(asset):
            print(f"{symbol} - 跳过新增仓位：净资产无效 {asset}")
            return 0

        risk_budget = asset * 0.01 * self.lever_input
        stop_distance = self.stop_input * atr
        # 输入有效仍可能出现乘法溢出或极小值下溢；不能让 inf 或 0 参与除法。
        if (not self.is_positive_number(risk_budget)
                or not self.is_positive_number(stop_distance)):
            print(f"{symbol} - 跳过新增仓位：风险预算或止损距离无效，"
                  f"budget={risk_budget}, distance={stop_distance}")
            return 0
        qty = risk_budget / stop_distance
        if not self.is_positive_number(qty):
            print(f"{symbol} - 跳过新增仓位：风险计算股数无效 {qty}")
            return 0
        print(f"{symbol} - 单份风险计算：asset={asset}, "
              f"risk_percent={self.lever_input}%, risk_budget={risk_budget}, "
              f"stop_distance={stop_distance}, qty={qty}")
        return qty

    # 已核对的拆合股事件：日期是开始按新股数/新价格交易的市场日期。
    # 因子是“新价格 / 旧价格”：1 拆 5 填 1/5，5 合 1 填 5。
    # 当前只维护下列四标的的列示拆股，不代表其他日期/标的没有公司行动。
    # 增加标的、延长回测区间或实盘继续运行时，须核对并维护此表。
    # 来源及边界见 docs/strategy-review/corporate-actions-v8.1-20261102.md。
    # 不在策略回调中调用 OpenD，也不根据股价跌幅或持仓变化猜测拆股。
    def get_corporate_actions(self):
        from datetime import datetime
        actions = {
            'US.TSLA': [('2020-08-31', 1 / 5), ('2022-08-25', 1 / 3)],
            'US.AAPL': [('2020-08-31', 1 / 4)],
            'US.NVDA': [('2021-07-20', 1 / 4), ('2024-06-10', 1 / 10)],
            'US.GOOGL': [('2022-07-18', 1 / 20)],
        }
        for symbol_name, events in actions.items():
            previous_day = ''
            for event_day, factor in events:
                parsed_day = datetime.strptime(event_day, '%Y-%m-%d').strftime('%Y-%m-%d')
                if (parsed_day != event_day or event_day <= previous_day
                        or not self.is_positive_number(factor)):
                    raise ValueError(f"{symbol_name} - 拆合股事件的日期顺序或因子无效")
                previous_day = event_day
        return actions

    # 返回两个日期口径之间的累计价格因子及事件日期列表。
    # 必须满足 source_day < 事件日 <= target_day：同日成交已是新口径，不再调整。
    # 只应用截至当前回测交易日期已生效的事件，不提前应用未来的拆股。
    def get_split_factor(self, symbol, source_day, target_day):
        if (not isinstance(source_day, str) or not isinstance(target_day, str)
                or source_day > target_day):
            raise ValueError(f"{symbol} - 价格基准日期无效：{source_day} -> {target_day}")
        factor = 1.0
        applied_days = []
        for event_day, event_factor in self.corporate_actions.get(get_symbol_code(symbol), []):
            if source_day < event_day <= target_day:
                factor *= event_factor
                applied_days.append(event_day)
        if not self.is_positive_number(factor):
            raise ValueError(f"{symbol} - 累计拆合股价格因子无效：{factor}")
        return factor, applied_days

    # 启动恢复用：把最近入场订单的参考均价统一到当前价格口径。
    # 未跨已登记事件时沿用订单均价；跨事件时检查实际成交日期的价格口径。
    # 创建日期只用于筛选可能跨事件的订单，不把挂单日当作实际成交日。
    # 只有所有成交对应同一因子时，才可直接换算该订单均价；不读取成交股数。
    # 同一订单的成交若跨越不同口径，停止恢复，留待逐笔成交重建，不能猜测。
    def adjust_reference_order_price(self, symbol, order_id, original_price):
        from datetime import datetime
        today = device_time(self.time_zone).strftime('%Y-%m-%d')
        events = self.corporate_actions.get(get_symbol_code(symbol), [])
        if not any(event_day <= today for event_day, _ in events):
            return original_price
        created = order_create_time(order_id, time_zone=self.time_zone)
        if not isinstance(created, datetime):
            raise ValueError(f"{symbol} - 参考订单创建时间无效：{created}")
        created_day = created.strftime('%Y-%m-%d')
        _, possible_events = self.get_split_factor(symbol, created_day, today)
        if not possible_events:
            return original_price

        execution_ids = order_executionid(order_id)
        if not isinstance(execution_ids, (list, tuple)) or not execution_ids:
            raise ValueError(f"{symbol} - 参考订单可能跨拆合股，但查不到成交明细：{order_id}")
        common_factor = None
        seen = set()
        for execution_id in execution_ids:
            if execution_id in seen:
                continue
            seen.add(execution_id)
            filled_at = execution_time(execution_id, time_zone=self.time_zone)
            if not isinstance(filled_at, datetime):
                raise ValueError(f"{symbol} - 参考订单成交时间无效：{execution_id}")
            filled_day = filled_at.strftime('%Y-%m-%d')
            if filled_day < created_day:
                raise ValueError(f"{symbol} - 成交日期早于订单创建日期：{execution_id}")
            factor, _ = self.get_split_factor(symbol, filled_day, today)
            if common_factor is None:
                common_factor = factor
            elif factor != common_factor:
                raise ValueError(f"{symbol} - 参考订单的成交跨越不同拆合股口径，"
                                 "须逐笔核对参考价，不能直接恢复")
        if common_factor is None:
            raise ValueError(f"{symbol} - 参考订单没有有效成交日期")
        adjusted_price = original_price * common_factor
        if not self.is_positive_number(adjusted_price):
            raise ValueError(f"{symbol} - 拆合股后的参考成交均价无效：{adjusted_price}")
        print(f"{symbol} - 启动参考价统一：order_id={order_id}, "
              f"原订单均价={original_price}, 当前口径均价={adjusted_price}, "
              f"价格因子={common_factor}, 截至交易日={today}, 事件={possible_events}")
        return adjusted_price

    # 为每日准备返回价格修正字段，不直接写入 symbol_dict。
    # 调用方在行情、ATR 与修正字段全部有效后一次性写入，避免只调整一半。
    # price_basis_day 随成功准备推进，同一事件不重复应用；空仓只推进日期。
    # 只调整 stop/next，层数不变；账户股数由平台处理，通道和 ATR 重新读取。
    def sync_corporate_actions(self, symbol, symbol_dict, price_day):
        import math
        updates = {'price_basis_day': price_day}
        if symbol_dict[self.BUY_COUNT] == 0:
            return updates, None
        source_day = symbol_dict.get('price_basis_day')
        factor, applied_days = self.get_split_factor(symbol, source_day, price_day)
        if not applied_days:
            return updates, None
        previous = {}
        for key in (self.STOP_PRICE, self.NEXT_PRICE):
            value = symbol_dict.get(key)
            # 门槛允许为有限的零或负值；不能把合法的价格公式结果误判为数据缺失。
            if (not isinstance(value, (int, float)) or isinstance(value, bool)
                    or not math.isfinite(value)):
                raise ValueError(f"{symbol} - 拆合股前的 {key} 门槛无效：{value}")
            converted = value * factor
            if not math.isfinite(converted):
                raise ValueError(f"{symbol} - 拆合股后的 {key} 门槛无效：{converted}")
            previous[key] = value
            updates[key] = converted
        message = (f"{symbol} - 拆合股门槛同步：{source_day} -> {price_day}, "
                   f"事件={applied_days}, 价格因子={factor}, "
                   f"stop={previous[self.STOP_PRICE]} -> {updates[self.STOP_PRICE]}, "
                   f"next={previous[self.NEXT_PRICE]} -> {updates[self.NEXT_PRICE]}, "
                   f"层数保持 {symbol_dict[self.BUY_COUNT]}")
        return updates, message

    # 根据所有标的的 buy_count 重算两种方向的占用，避免多空抵消或互占额度。
    # 正份数累加到 total_long；负份数取绝对值累加到 total_short。
    # 例如 A +3、B -2，得到市场多头 3 层、空头 2 层，两边各自还可加到 10 层。
    # 同时，A 自身还可加 1 层、B 自身还可加 2 层，受单标的 4 层限制。
    # can_add_unit 用这些计数检查市场额度；本方法只更新计数，不返回数值。
    # 每次份数变化后调用，启动恢复、加仓和平仓都重新按标的记录统计。
    # 平掉多头只释放多头额度，买回空头只释放空头额度；两个方向上限互不抵扣。
    # 份数表示策略层数，不是股数、金额、购买力或保证金。
    # 该数值来自内部记录，当前按提交成功更新，不能替代账户实际成交/持仓。
    def refresh_total_units(self):
        self.total_long = 0
        self.total_short = 0
        for state in self.symbols.values():
            count = state.get(self.BUY_COUNT, 0)
            if count > 0:
                self.total_long += count
            elif count < 0:
                self.total_short += abs(count)

    # 下单前检查是否还能新增 1 层；开仓和加仓共用，多头和空头共用。
    # 调用方已确认实际持仓方向与内部份数匹配，side 是计划增加的持仓方向。
    # 单标的看 abs(buy_count)：+3 和 -3 都表示该方向已占用 3 层。
    # 市场只看相应方向总数：多头使用 total_long，空头使用 total_short。
    # 两级限制都要满足：单标的从 3 到 4、市场从 9 到 10 都允许；已满则拒绝。
    # 这里只重算派生总数并返回 True/False，不下单、不改份数或止损/加仓线。
    def can_add_unit(self, symbol, side):
        count = self.symbols[get_symbol_code(symbol)][self.BUY_COUNT]
        if not self.is_integer_number(count):
            print(f"{symbol} - 无法新增：内部份数无效 {count}")
            return False
        self.refresh_total_units()
        symbol_units = abs(count)
        if side == PositionSide.LONG:
            direction, market_units = "多头", self.total_long
        elif side == PositionSide.SHORT:
            direction, market_units = "空头", self.total_short
        else:
            raise ValueError(f"新增层数的方向必须是 LONG/SHORT，实际为 {side}")
        if symbol_units >= self.max_symbol_units_input:
            print(f"{symbol} - 无法新增{direction}：单标的已占用 {symbol_units} 层，"
                  f"上限 {self.max_symbol_units_input}，首次建仓计 1 层")
            return False
        if market_units >= self.max_market_units_input:
            print(f"{symbol} - 无法新增{direction}：市场{direction}已占用 {market_units} 层，"
                  f"上限 {self.max_market_units_input}；本标的已占用 {symbol_units} 层")
            return False
        return True

    # 查询实际账户持仓，返回 (方向, 接口返回的原始数量)。不修改策略记录。
    # 所有调用处共用这一个方法，保持启动、交易判断和下单前复查的口径一致。
    # 无持仓时 position_side 可能报“持仓方向无数据”，所以先查询持仓数量：
    #   成功返回 0 -> 直接返回 NONE，不再查询方向；
    #   返回非零有效数量 -> 再查询并确认 LONG/SHORT；
    #   查询异常/数据无效 -> 抛出，调用方决定跳过还是停止启动，绝不猜成空仓。
    def get_position_state(self, symbol):
        holding = position_holding_qty(symbol)
        if (not isinstance(holding, (int, float)) or isinstance(holding, bool)):
            raise ValueError(f"{symbol} - 持仓数量无效：{holding}")
        if holding == 0:
            return PositionSide.NONE, holding
        # 数量可能带负号；这里用绝对值只检查是否有效，不用正负号推断方向。
        # 实际回补数量也会取 abs(holding)，确保提交的是正数股数。
        if not self.is_positive_number(abs(holding)):
            raise ValueError(f"{symbol} - 持仓数量无效：{holding}")
        side = position_side(symbol)
        if side not in (PositionSide.LONG, PositionSide.SHORT):
            raise ValueError(f"{symbol} - 非零持仓方向无效：qty={holding}, side={side}")
        return side, holding

    # 为一个标的准备日线通道和 ATR，成功返回 True，数据未就绪则返回 False。
    # symbol_dict 是 self.symbols 中该标的的状态字典，成功时会原地更新。
    # time_day 保留原 prepared_day 的“日号”口径；price_day 是完整市场日期。
    # 主循环同时核对完整日期，避免相隔一个月的同一日号漏掉公司行动同步。
    # 先在 daily 临时字典内算完全部数据，再一次性写入正式状态。
    # 这样通道读到一半或 ATR 报错时，旧状态不会被部分覆盖。
    # 失败不会改 prepared_day，后续有效回调继续重试；其他标的可以正常准备。
    def prepare_daily_data(self, symbol, symbol_dict, time_day, price_day=None):
        daily = {}
        try:
            if price_day is None:
                price_day = device_time(self.time_zone).strftime('%Y-%m-%d')
            need_len = max(self.enter_input, self.exit_input)
            # select=2 从上一根已完成日线开始，避开当天尚未完成的日线。
            # enter_input 默认 20，取前 20 根日线的最高/最低作入场通道；
            # exit_input 默认 10，取前 10 根日线的最低/最高作退出通道。
            for i in range(2, need_len + 2):
                high = bar_high(symbol, BarType.D1, i)
                low = bar_low(symbol, BarType.D1, i)
                if i == 2:
                    # 用首根有效日线初始化四条通道，后续逐根比较更新。
                    daily[self.LONG_ENTER] = high
                    daily[self.LONG_EXIT] = low
                    daily[self.SHORT_ENTER] = low
                    daily[self.SHORT_EXIT] = high
                if i < self.enter_input + 2:
                    daily[self.LONG_ENTER] = max(daily[self.LONG_ENTER], high)
                    daily[self.SHORT_ENTER] = min(daily[self.SHORT_ENTER], low)
                if i < self.exit_input + 2:
                    daily[self.LONG_EXIT] = min(daily[self.LONG_EXIT], low)
                    daily[self.SHORT_EXIT] = max(daily[self.SHORT_EXIT], high)
            atr = atr_atr(symbol, self.atr_input, BarType.D1, 2)
        except APIException as ex:
            # 回测开始阶段可能没有足够历史数据；记录原因并交给下次回调重试。
            print(f"{symbol} - 日度行情准备失败，本轮跳过，后续回调重试：{ex}")
            return False
        if not self.is_positive_number(atr):
            print(f"{symbol} - ATR 未就绪 ({atr})，本轮跳过，后续回调重试")
            return False
        try:
            price_updates, action_message = self.sync_corporate_actions(
                symbol, symbol_dict, price_day)
        except (APIException, ValueError) as ex:
            # 不提交基于半更新行情或旧价格口径的订单，保留原状态等待后续处理。
            print(f"{symbol} - 公司行动门槛同步失败，本轮不交易，后续重试：{ex}")
            return False
        daily[self.ATR] = atr
        daily['prepared_day'] = time_day
        daily.update(price_updates)
        symbol_dict.update(daily)
        if action_message:
            print(action_message)
        print(f"{symbol} - 日度行情准备完成：{symbol_dict}")
        return True

    def custom_indicator(self):
        print("custom")
        pass

    def handle_data(self):  # K线推送、Tick推送、固定时间间隔、指定时刻，这4种事件会触发handle_data()函数
        print("触发了handle" )
        # 下方交易辅助函数定义在 handle_data 内部，沿用原策略的组织方式。
        # 它们不是类方法，因此调用时显式传 self，例如 add_short(self, price, symbol)。
        # 类方法则通过 self.get_position_state(symbol) 调用，Python 自动传入 self。
        def should_long(self, symbol, high):
            # 先进行趋势判断，这里有多头趋势和最高价是否上穿均线两种方式
            ema_bullish = is_ema_bullish_alignment(symbol, BarType.D1, DataType.CLOSE)
            ema_line = ema(symbol, self.ema_input, BarType.D1, DataType.CLOSE, 2)
            # volume = volume_ratio(symbol)
            print(str.format("{} - 判断是否需要做多  ema bullish = {} ,ema  = {}, need long  = {}, ema alignment  = {}", symbol, ema_bullish, ema_line, self.need_long_input, self.ema_alignment_input))
            ema_result = False
            if self.ema_alignment_input:
                ema_result = ema_bullish
            else:
                ema_result =  high > ema_line
            return  ema_result and self.need_long_input
            pass
        # 判断是否允许新增空头；返回 True/False，不下单也不修改持仓。
        # 启用排列过滤时看日线 EMA 空头排列，否则比较上一小时最低价与日线 EMA。
        # need_short_input=False 只阻止开空/加空；已有空仓的退出不调用此函数。
        def should_short(self, symbol, low):
            ema_bearish = is_ema_bearish_alignment(symbol, BarType.D1, DataType.CLOSE)
            ema_line = ema(symbol, self.ema_input, BarType.D1, DataType.CLOSE, 2)
            print(str.format("{} - 判断是否需要做空 ema bearish = {}, ema = {}, need short = {}, ema alignment  = {}", symbol, ema_bearish, ema_line, self.need_short_input, self.ema_alignment_input))
            ema_result = False
            if self.ema_alignment_input:
                ema_result = ema_bearish
            else:
                ema_result = low < ema_line
            return ema_result and self.need_short_input
            pass

        # 四个交易入口都返回 True/False：True 只表示取得订单 ID 并更新内部记录。
        # 开关和趋势信号由外层 should_long/should_short 负责，平仓不受开关限制。
        # 持仓在外层查询用于选择分支，下单前再查询一次用于核对方向变化。
        def submit_market_order(self, symbol, qty, side):
            # 集中处理重复的提交异常和空 ID；这里不修改任何份数或门槛。
            # 下单方向只用 BUY/SELL，平台根据实际持仓转换为卖空/买回。
            try:
                order_id = place_market(symbol, qty, side, TimeInForce.DAY)
            except (APIException, ValueError) as ex:
                print(f"{symbol} - 市价单提交失败，保留状态：{ex}")
                return None
            if not order_id:
                print(f"{symbol} - 市价单未返回订单 ID，保留状态")
                return None
            print(f"{symbol} - 市价单已提交：order_id={order_id}，不是成交确认")
            return order_id

        def add_long(self, price, symbol):
            # 首次开多或加一份多仓；price 沿用通道/加仓门槛，不是成交均价。
            symbol_dict = self.symbols[get_symbol_code(symbol)]
            qty = symbol_dict[self.PAR]
            if not self.is_positive_number(qty):
                print(f"{symbol} - 跳过开多/加多：数量无效 {qty}")
                return False
            try:
                side, _ = self.get_position_state(symbol)
                count = symbol_dict[self.BUY_COUNT]
                if not ((side == PositionSide.NONE and count == 0)
                        or (side == PositionSide.LONG and count > 0)):
                    print(f"{symbol} - 跳过开多/加多：方向与份数不匹配，side={side}, count={count}")
                    return False
                if not self.can_add_unit(symbol, PositionSide.LONG):
                    return False
                # 按市价单/盘中口径查询账户最大可买数量，包含账户允许的融资。
                # 容量查询不改变风险公式；不足计划一整份时跳过，不缩量后仍计一份。
                available = max_qty_to_buy_on_margin(
                    symbol, order_type=OrdType.MKT, order_trade_session_type=TSType.RTH)
                if not self.is_positive_number(available) or available < qty:
                    print(f"{symbol} - 跳过开多/加多：需 {qty}，最大可买 {available}")
                    return False
            except (APIException, ValueError) as ex:
                print(f"{symbol} - 开多/加多查询失败，保留状态：{ex}")
                return False
            if not submit_market_order(self, symbol, qty, OrderSide.BUY):
                return False
            # 取得 ID 后先计一份，成交跟踪仍暂缓；多头止损在下方，加仓线在上方。
            symbol_dict[self.BUY_COUNT] += 1
            self.refresh_total_units()
            symbol_dict[self.STOP_PRICE] = price - self.stop_input * symbol_dict[self.ATR]
            symbol_dict[self.NEXT_PRICE] = price + self.pyramid_input * symbol_dict[self.ATR]
            return True

        def cancel_long(self, symbol):
            # 卖出全部实际多仓；冻结订单可能导致可卖数量不足，本次不部分平仓。
            symbol_dict = self.symbols[get_symbol_code(symbol)]
            try:
                side, holding = self.get_position_state(symbol)
                if side != PositionSide.LONG or symbol_dict[self.BUY_COUNT] <= 0:
                    print(f"{symbol} - 跳过卖出平仓：方向/份数不匹配，side={side}")
                    return False
                qty = abs(holding)
                available = max_qty_to_sell(symbol)
                if not self.is_positive_number(available) or available < qty:
                    print(f"{symbol} - 卖出平仓受限，保留状态后续重试：持仓={qty}，可卖={available}")
                    return False
            except (APIException, ValueError) as ex:
                print(f"{symbol} - 卖出平仓查询失败，保留状态：{ex}")
                return False
            if not submit_market_order(self, symbol, qty, OrderSide.SELL):
                return False
            # 查询或提交失败不会走到这里，只有取得订单 ID 后才清记录和释放额度。
            # 此时仍不是全部成交确认；实际持仓尚未归零时，主循环会阻止再次入场。
            symbol_dict[self.BUY_COUNT] = 0
            self.refresh_total_units()
            symbol_dict[self.STOP_PRICE] = None
            symbol_dict[self.NEXT_PRICE] = None
            return True

        def add_short(self, price, symbol):
            # 与 add_long 同一流程；空头份数为负，止损在上方，加仓线在下方。
            symbol_dict = self.symbols[get_symbol_code(symbol)]
            qty = symbol_dict[self.PAR]
            if not self.is_positive_number(qty):
                print(f"{symbol} - 跳过开空/加空：数量无效 {qty}")
                return False
            try:
                side, _ = self.get_position_state(symbol)
                count = symbol_dict[self.BUY_COUNT]
                if not ((side == PositionSide.NONE and count == 0)
                        or (side == PositionSide.SHORT and count < 0)):
                    print(f"{symbol} - 跳过开空/加空：方向与份数不匹配，side={side}, count={count}")
                    return False
                if not self.can_add_unit(symbol, PositionSide.SHORT):
                    return False
                available = max_qty_to_sell_short(
                    symbol, order_type=OrdType.MKT, order_trade_session_type=TSType.RTH)
                if not self.is_positive_number(available) or available < qty:
                    print(f"{symbol} - 跳过开空/加空：需 {qty}，可卖空 {available}")
                    return False
            except (APIException, ValueError) as ex:
                print(f"{symbol} - 开空/加空查询失败，保留状态：{ex}")
                return False
            if not submit_market_order(self, symbol, qty, OrderSide.SELL):
                return False
            symbol_dict[self.BUY_COUNT] -= 1
            self.refresh_total_units()
            symbol_dict[self.STOP_PRICE] = price + self.stop_input * symbol_dict[self.ATR]
            symbol_dict[self.NEXT_PRICE] = price - self.pyramid_input * symbol_dict[self.ATR]
            return True

        def cancel_short(self, symbol):
            # 与 cancel_long 同一流程；回补全部实际空仓，受限时保留状态等待重试。
            symbol_dict = self.symbols[get_symbol_code(symbol)]
            try:
                side, holding = self.get_position_state(symbol)
                if side != PositionSide.SHORT or symbol_dict[self.BUY_COUNT] >= 0:
                    print(f"{symbol} - 跳过回补：方向/份数不匹配，side={side}")
                    return False
                qty = abs(holding)
                available = max_qty_to_buyback(symbol)
                if not self.is_positive_number(available) or available < qty:
                    print(f"{symbol} - 回补受限，保留状态后续重试：持仓={qty}，可买回={available}")
                    return False
            except (APIException, ValueError) as ex:
                print(f"{symbol} - 回补查询失败，保留状态：{ex}")
                return False
            if not submit_market_order(self, symbol, qty, OrderSide.BUY):
                return False
            symbol_dict[self.BUY_COUNT] = 0
            self.refresh_total_units()
            symbol_dict[self.STOP_PRICE] = None
            symbol_dict[self.NEXT_PRICE] = None
            return True


        def can_trade_now(self):
            if self.market_type == Market.US:
                mkt_status = USmarket_status(Contract("US.AAPL"))
                print(str.format("当前市场状态:{}", mkt_status))
                if  mkt_status == USMktStatus.RTH:
                    return True
                else:
                    return False
            return True
            pass

        ###############################
        # handle_data() 逻辑从这里开始
        ###############################
        mkt_status = can_trade_now(self)
        if mkt_status == False:
            print(str.format("当前市场不可交易"))
            return
        market_time = device_time(self.time_zone)
        time_day = market_time.day
        price_day = market_time.strftime('%Y-%m-%d')
        is_first_bar = self.current_day !=time_day
        self.current_day = time_day
        time_hour_str = market_time.strftime("%H")
        time_min_str = market_time.strftime("%M")
        print(str.format("查询到时间: hour = {} , min = {}", time_hour_str, time_min_str))
        time_int = int(time_hour_str) * 60 + int(time_min_str)
        if abs(time_int - self.current_time) < 10: #两次触发小于10分钟
            print(str.format("重复了, time_int = {}, current_time = {}", time_int, self.current_time))
            return
        self.current_time = time_int
        for symbol_name, symbol_dict in self.symbols.items():
            symbol = Contract(symbol_name)
            if (is_first_bar or symbol_dict.get('prepared_day') != time_day
                    or symbol_dict.get('price_basis_day') != price_day):
                # 当天首轮或该标的还未就绪时先准备日线数据。
                # 失败不会写入 prepared_day，所以下次仍进入这里重试。
                # 无论本次成功与否，都沿用原策略规则：准备当轮跳过交易。
                self.prepare_daily_data(symbol, symbol_dict, time_day, price_day)
                # 保留原日度准备轮次不交易；失败只跳过本标的并等待重试。
                continue

            high = bar_high(symbol, BarType.H1, 2)
            low = bar_low(symbol, BarType.H1, 2)
            # 本轮计划股数按每份风险预算计算；返回 0 时开仓/加仓会跳过，退出仍检查。
            symbol_dict[self.PAR] = self.get_unit_qty(symbol, symbol_dict[self.ATR])
            # print(bar_high(self.运行标的1, BarType.H1, 2), bar_low(self.运行标的1, BarType.H1, 2))
            print(str.format('{} - handle 触发，关键参数1  long_enter = {}, long_exit = {}, short_enter = {}, short_exit = {}, next = {}, stop = {}, high = {}, low = {}', symbol, symbol_dict[self.LONG_ENTER], symbol_dict[self.LONG_EXIT], symbol_dict[self.SHORT_ENTER], symbol_dict[self.SHORT_EXIT], symbol_dict[self.NEXT_PRICE], symbol_dict[self.STOP_PRICE], high, low))
            # 净资产和风险明细已由 get_unit_qty 打印，避免这里再次查询失败阻断退出。
            print(str.format("{} - handle 触发，关键参数2 atr = {}, par = {}", symbol, symbol_dict[self.ATR], symbol_dict[self.PAR]))
            try:
                side, _ = self.get_position_state(symbol)
            except (APIException, ValueError) as ex:
                print(f"{symbol} - 持仓查询失败，跳过本标的：{ex}")
                continue
            # 只在明确无持仓且内部 0 份时进入入场分支。
            # 已提交但持仓尚未更新、手工改变持仓等情况先跳过，不能当成新的空仓。
            count = symbol_dict[self.BUY_COUNT]
            if not self.is_integer_number(count):
                print(f"{symbol} - 内部份数无效，跳过本标的：{count}")
                continue
            if ((side == PositionSide.NONE and count != 0)
                    or (side == PositionSide.LONG and count <= 0)
                    or (side == PositionSide.SHORT and count >= 0)):
                print(f"{symbol} - 实际持仓与内部份数不匹配，跳过本标的：side={side}, count={count}")
                continue
            if side != PositionSide.NONE and (symbol_dict[self.STOP_PRICE] is None
                                             or symbol_dict[self.NEXT_PRICE] is None):
                print(f"{symbol} - 已有持仓但管理门槛缺失，跳过本标的：side={side}")
                continue
            if side == PositionSide.LONG: #正在做多
                print("正在做多")
                # 每日准备已统一价格口径；保留独立止损和通道退出两条判断。
                # 不再通过清零止损规避公司行动；失败时交易函数本身保留原状态。
                if (low <  symbol_dict[self.STOP_PRICE] or low < symbol_dict[self.LONG_EXIT]) :
                    # print(str.format("{} - cancel long , low :{}, stop price:{}, long exit :{} ", symbol, low, dict[self.STOP_PRICE], dict[self.LONG_EXIT]))
                    cancel_long(self, symbol)
                elif high > symbol_dict[self.NEXT_PRICE] and should_long(self, symbol, high):
                    # print(str.format("{} - add long , high :{}, next price:{}", symbol, high, dict[self.NEXT_PRICE]))
                    add_long(self, symbol_dict[self.NEXT_PRICE], symbol)
            elif side == PositionSide.SHORT:#正在做空
                print("正在做空")
                # 空头使用同一拆合股同步流程，不再将止损替换成极大值。
                if high > symbol_dict[self.STOP_PRICE] or high > symbol_dict[self.SHORT_EXIT]:
                    # print(str.format("{} - cancel short , high :{}, stop price:{}, short exit :{} ", symbol, high, dict[self.STOP_PRICE], dict[self.SHORT_EXIT],))
                    cancel_short(self, symbol)
                elif low < symbol_dict[self.NEXT_PRICE] and should_short(self, symbol, low):
                    # print(str.format("{} - add short , low :{}, next price:{}", symbol, low, dict[self.NEXT_PRICE]))
                    add_short(self, symbol_dict[self.NEXT_PRICE], symbol)
            elif side == PositionSide.NONE:
                print("无持仓，检查入场信号")
                if high > symbol_dict[self.LONG_ENTER] and low >  symbol_dict[self.LONG_ENTER] - self.stop_input * symbol_dict[self.ATR] and should_long(self, symbol, high): # 如果最低值已经触发了清仓，就没必要开仓了
                    # print(str.format("{} - enter long, high :{}, long enter :{}",symbol, high, dict[self.LONG_ENTER]))
                    add_long(self, symbol_dict[self.LONG_ENTER], symbol)
                elif low < symbol_dict[self.SHORT_ENTER] and high < symbol_dict[self.SHORT_ENTER] + self.stop_input * symbol_dict[self.ATR] and should_short(self, symbol, low): # 如果最高值已经触发了清仓，就没必要开仓了
                    # print(str.format("{} - enter short, low :{}, short enter :{}",symbol, low, dict[self.SHORT_ENTER]))
                    add_short(self, symbol_dict[self.SHORT_ENTER], symbol)
        pass
