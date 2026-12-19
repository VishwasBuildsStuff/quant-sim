use hft_matching_engine::order_book::OrderBook;
use hft_matching_engine::types::{AssetClass, Instrument, Order, OrderType, Side, TimeInForce};
use proptest::prelude::*;
use serde_json::{json, Value};

fn instrument() -> Instrument {
    Instrument {
        instrument_id: 7,
        symbol: "EXQ".to_owned(),
        asset_class: AssetClass::Equity,
        tick_size: 1,
        lot_size: 1,
        currency: "INR".to_owned(),
        exchange: "NSE".to_owned(),
    }
}

fn order(id: u64, trader: u32, side: Side, kind: OrderType, price: i64, quantity: u64) -> Order {
    Order::new(id, trader, 7, side, kind, price, quantity, TimeInForce::Day)
}

#[test]
fn golden_price_time_execution_and_book_state() {
    let mut book = OrderBook::new(instrument());
    book.add_order(order(1, 10, Side::Sell, OrderType::Limit, 100, 3))
        .unwrap();
    book.add_order(order(2, 20, Side::Sell, OrderType::Limit, 100, 4))
        .unwrap();
    book.add_order(order(3, 30, Side::Sell, OrderType::Limit, 101, 5))
        .unwrap();

    let trades = book
        .add_order(order(4, 40, Side::Buy, OrderType::Limit, 101, 9))
        .unwrap();
    let actual: Vec<Value> = trades
        .iter()
        .map(|trade| {
            json!({
                "trade_id": trade.trade_id,
                "aggressor_order_id": trade.aggressor_order_id,
                "passive_order_id": trade.passive_order_id,
                "price": trade.price,
                "quantity": trade.quantity,
                "aggressor_trader_id": trade.aggressor_trader_id,
                "passive_trader_id": trade.passive_trader_id,
            })
        })
        .collect();
    let expected: Vec<Value> =
        serde_json::from_str(include_str!("fixtures/price_time_execution.json")).unwrap();
    assert_eq!(
        actual, expected,
        "execution records must match the golden fixture"
    );
    assert_eq!(book.snapshot(10).asks, vec![(101, 3)]);
    assert_eq!(book.total_volume, 9);
    assert_eq!(book.last_trade_price, Some(101));
}

#[test]
fn fill_or_kill_does_not_consume_partial_liquidity() {
    let mut book = OrderBook::new(instrument());
    book.add_order(order(1, 10, Side::Sell, OrderType::Limit, 100, 3))
        .unwrap();

    let mut fok = order(2, 20, Side::Buy, OrderType::Limit, 100, 4);
    fok.time_in_force = TimeInForce::FOK;
    assert!(book.add_order(fok).unwrap().is_empty());
    assert_eq!(book.snapshot(10).asks, vec![(100, 3)]);
    assert_eq!(book.total_volume, 0);
}

#[test]
fn limit_orders_match_only_crossing_prices_on_both_sides() {
    let mut book = OrderBook::new(instrument());
    book.add_order(order(1, 10, Side::Sell, OrderType::Limit, 100, 2))
        .unwrap();
    book.add_order(order(2, 11, Side::Sell, OrderType::Limit, 101, 3))
        .unwrap();

    let trades = book
        .add_order(order(3, 20, Side::Buy, OrderType::Limit, 100, 5))
        .unwrap();
    assert_eq!(trades.iter().map(|trade| trade.quantity).sum::<u64>(), 2);
    assert_eq!(book.best_bid(), Some((100, 3)));
    assert_eq!(book.best_ask(), Some((101, 3)));

    let trades = book
        .add_order(order(4, 30, Side::Sell, OrderType::Limit, 100, 4))
        .unwrap();
    assert_eq!(trades.iter().map(|trade| trade.quantity).sum::<u64>(), 3);
    assert_eq!(book.best_bid(), None);
    assert_eq!(book.best_ask(), Some((100, 1)));
}

proptest! {
    #[test]
    fn same_side_depth_is_aggregated_and_sorted(
        orders in prop::collection::vec((0u8..8, 1u8..10), 1..60)
    ) {
        let mut book = OrderBook::new(instrument());
        let mut expected = std::collections::BTreeMap::<i64, u64>::new();
        for (index, (price_offset, quantity)) in orders.iter().copied().enumerate() {
            let price = 100 + i64::from(price_offset);
            *expected.entry(price).or_default() += u64::from(quantity);
            book.add_order(order(index as u64 + 1, 1, Side::Buy, OrderType::Limit, price, u64::from(quantity)))
                .unwrap();
        }

        let actual = book.snapshot(usize::MAX).bids;
        let expected: Vec<(i64, u64)> = expected.into_iter().rev().collect();
        prop_assert_eq!(actual, expected);
    }

    #[test]
    fn market_sweep_conserves_filled_quantity(
        quantities in prop::collection::vec(1u8..20, 1..20),
        requested in 1u16..300
    ) {
        let mut book = OrderBook::new(instrument());
        let mut available = 0u64;
        for (index, quantity) in quantities.iter().copied().enumerate() {
            let quantity = u64::from(quantity);
            available += quantity;
            book.add_order(order(index as u64 + 1, 2, Side::Sell, OrderType::Limit, 100 + index as i64, quantity))
                .unwrap();
        }

        let expected_filled = available.min(u64::from(requested));
        let trades = book
            .add_order(order(10_000, 3, Side::Buy, OrderType::Market, 0, u64::from(requested)))
            .unwrap();
        let trade_quantity: u64 = trades.iter().map(|trade| trade.quantity).sum();
        let remaining_quantity: u64 = book.snapshot(usize::MAX).asks.iter().map(|(_, qty)| qty).sum();

        prop_assert_eq!(trade_quantity, expected_filled);
        prop_assert_eq!(book.total_volume, expected_filled);
        prop_assert_eq!(remaining_quantity + trade_quantity, available);
        prop_assert!(trades.windows(2).all(|pair| pair[0].price <= pair[1].price));
    }
}
