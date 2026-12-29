import java.util.*;

public final class Ledger {
    record Delivery(String account, String event, int revision, int amount) {}

    // Event IDs are unique within each account. A higher revision replaces
    // an earlier amount. Repeated deliveries have no effect. Order is arbitrary.
    static Map<String, Integer> totals(List<Delivery> deliveries) {
        var balances = new TreeMap<String, Integer>();
        var latest = new HashMap<String, Delivery>();
        for (var item : deliveries) {
            var previous = latest.get(item.event());
            if (previous != null && previous.revision() >= item.revision()) continue;
            latest.put(item.event(), item);
            balances.merge(item.account(), item.amount(), Integer::sum);
        }
        return balances;
    }

    public static void main(String[] args) {
        var input = List.of(
            new Delivery("North", "a", 1, 120),
            new Delivery("South", "a", 1, 45),
            new Delivery("North", "a", 3, 80),
            new Delivery("North", "a", 2, 100),
            new Delivery("North", "a", 3, 80),
            new Delivery("North", "b", 1, -30)
        );
        var actual = totals(input);
        System.out.println(actual);
        if (!actual.equals(Map.of("North", 50, "South", 45))) throw new AssertionError("Wrong final balances");
    }
}
