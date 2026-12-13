import java.math.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.time.*;
import java.util.*;
import java.util.regex.*;

public class Analytics {
    static final MathContext MC = new MathContext(64, RoundingMode.HALF_EVEN);
    static void require(boolean ok, String message) { if (!ok) throw new IllegalArgumentException(message); }
    @SuppressWarnings("unchecked") static Map<String,Object> obj(Object x) { return (Map<String,Object>) x; }
    @SuppressWarnings("unchecked") static List<Object> list(Object x) { return (List<Object>) x; }
    @SuppressWarnings("unchecked") static List<Map<String,Object>> rows(Object x) { return (List<Map<String,Object>>) x; }
    static String str(Object x) { return Objects.requireNonNull(x, "Нет обязательного поля").toString(); }
    static Map<String,Object> map(Object... pairs) {
        Map<String,Object> m = new LinkedHashMap<>();
        for (int i=0; i<pairs.length; i+=2) m.put(str(pairs[i]), pairs[i+1]);
        return m;
    }
    static BigDecimal num(Object x) {
        BigDecimal n = new BigDecimal(str(x)); require(n.signum()>=0, "Отрицательное число"); return n.stripTrailingZeros();
    }
    static int integer(Object x) { require(x instanceof Integer || x instanceof BigInteger, "Ожидается целое число"); return num(x).intValueExact(); }
    static boolean bool(Object x) { require(x instanceof Boolean, "Ожидается true/false"); return (boolean)x; }
    static LocalDate day(Object x) { return LocalDate.parse(str(x)); }
    static Instant time(Object x) { return OffsetDateTime.parse(str(x)).toInstant(); }
    static BigDecimal div(Object a, int b) { return b==0 ? null : new BigDecimal(str(a)).divide(BigDecimal.valueOf(b), MC); }
    static Map<String,Object> value(Object n, String state) { return map("state",state,"value",n); }
    static Map<String,Object> ratio(Object a, int b) { return value(div(a,b), b==0 ? "undefined" : "value"); }
    static Map<String,Map<String,Object>> index(Object data) {
        Map<String,Map<String,Object>> m = new LinkedHashMap<>();
        for (Map<String,Object> r: rows(data)) require(m.putIfAbsent(str(r.get("id")),r)==null, "Повтор ID");
        return m;
    }
    interface Analysis { Map<String,Object> run(); }
    abstract static class Base implements Analysis {
        final Map<String,Object> d;
        Base(Map<String,Object> input) { d=input; }
    }
    static class Product extends Base {
        Product(Map<String,Object> d) { super(d); }
        public Map<String,Object> run() {
            LocalDate start=day(d.get("start")), end=day(d.get("end")); require(!start.isAfter(end), "Обратный период");
            Map<String,Object> ds=obj(d.get("dataset")), regs=obj(d.get("registrations")), r=new LinkedHashMap<>();
            LocalDate first=day(ds.get("coverage_start")), last=day(ds.get("coverage_end"));
            require(!first.isAfter(last), "Неверный охват");
            int scale=integer(ds.getOrDefault("minor_per_major",100));
            require(List.of(1,10,100,1000).contains(scale) && (!"RUB".equals(ds.get("currency")) || scale==100), "Денежная единица");
            boolean full=bool(ds.get("complete")) && !first.isAfter(start) && !last.isBefore(end);
            Map<String,LocalDate> registrations=new LinkedHashMap<>(); regs.forEach((p,v)->registrations.put(p,day(v)));
            Map<LocalDate,Integer> dau=new LinkedHashMap<>(); start.datesUntil(end.plusDays(1)).forEach(t->dau.put(t,0));
            Set<Object> visits=new HashSet<>(); Set<String> active=new HashSet<>(), payers=new HashSet<>(); BigDecimal revenue=BigDecimal.ZERO;
            for (Map<String,Object> row: rows(d.get("days"))) {
                String p=str(row.get("player_id")); LocalDate t=day(row.get("day"));
                require(registrations.containsKey(p) && !t.isBefore(registrations.get(p)) && !t.isBefore(first) && !t.isAfter(last), "Аккаунт или день");
                require(visits.add(List.of(p,t)), "Повтор аккаунта за день");
                BigDecimal amount=num(row.get("revenue")).multiply(BigDecimal.valueOf(scale));
                require(amount.stripTrailingZeros().scale()<=0, "Доля минимальной денежной единицы");
                if (dau.containsKey(t)) {
                    dau.put(t,dau.get(t)+1); active.add(p); revenue=revenue.add(amount);
                    if (amount.signum()>0) payers.add(p);
                }
            }
            r.putAll(map("active_players",value(active.size(),"value"),"paying_players",value(payers.size(),"value"),
                "revenue",value(div(revenue,scale),"value"),"arpu",ratio(div(revenue,scale),active.size()),
                "arppu",ratio(div(revenue,scale),payers.size()),"paying_share_percent",ratio(100L*payers.size(),active.size())));
            dau.forEach((t,n)->r.put("dau_"+t,value(n,"value")));
            if (!full) r.replaceAll((k,v)->value(null,"no_data"));
            List<Object> windows=list(d.getOrDefault("retention_days",List.of(1,7)));
            require(!windows.isEmpty() && new HashSet<>(windows).size()==windows.size(), "Окна удержания");
            for (Object window: windows) {
                int k=integer(window), cohort=0, eligible=0, returned=0; require(k>0 && k<=36500,"Окно удержания");
                for (String p: registrations.keySet()) {
                    LocalDate t=registrations.get(p); if (t.isBefore(start) || t.isAfter(end)) continue;
                    cohort++; if (!t.plusDays(k).isAfter(end)) { eligible++; if (visits.contains(List.of(p,t.plusDays(k)))) returned++; }
                }
                String state=!full ? "no_data" : eligible>0 ? "value" : cohort>0 ? "not_observed" : "undefined";
                Map<String,Object> metric=value(state.equals("value") ? div(100L*returned,eligible) : null,state);
                metric.putAll(map("returned",state.equals("value") ? returned : null,"eligible",List.of("value","undefined").contains(state) ? eligible : null,"immature",cohort-eligible));
                r.put("d"+k+"_percent",metric);
            }
            return map("game_id",d.get("game_id"),"currency",ds.get("currency"),"metrics",r);
        }
    }
    static class Snapshot {
        final Map<String,Object> row; final Instant observed, obtained; final Object payload;
        Snapshot(Map<String,Object> r, Instant a, Instant b, Object p) { row=r; observed=a; obtained=b; payload=p; }
        int compare(Snapshot old) { int c=observed.compareTo(old.observed); return c==0 ? obtained.compareTo(old.obtained) : c; }
    }
    static void latest(Map<List<Object>,Snapshot> index, List<Object> key, Snapshot s) {
        Snapshot old=index.get(key); int c=old==null ? 1 : s.compare(old);
        if (c==0) require(s.payload.equals(old.payload), "Конфликт равноприоритетных снимков");
        if (c>0 || c==0 && str(s.row.get("id")).compareTo(str(old.row.get("id")))<0) index.put(key,s);
    }
    static BigDecimal quantile(List<BigDecimal> x, String p) {
        if (x.isEmpty()) return null;
        BigDecimal h=BigDecimal.valueOf(x.size()-1).multiply(new BigDecimal(p)); int i=h.intValue();
        return x.get(i).add(h.subtract(BigDecimal.valueOf(i)).multiply(x.get(Math.min(i+1,x.size()-1)).subtract(x.get(i)),MC),MC);
    }
    static class Market extends Base {
        Market(Map<String,Object> d) { super(d); }
        public Map<String,Object> run() {
            Instant cutoff=time(d.get("as_of")); LocalDate cutoffDay=OffsetDateTime.parse(str(d.get("as_of"))).toLocalDate();
            Map<String,Map<String,Object>> games=index(d.get("games")), sources=index(d.get("datasets")), approved=new LinkedHashMap<>();
            List<String> excluded=new ArrayList<>();
            int width=integer(d.getOrDefault("window_days",30)), age=integer(d.getOrDefault("max_age_days",30));
            require(width>0 && width<=36500,"Временное окно");
            for (String gid: games.keySet()) {
                Map<String,Object> g=games.get(gid); if (!bool(g.get("approved")) || !Objects.equals(g.get("monetization"),d.get("monetization"))) continue;
                require(!str(g.get("selection_reason")).isEmpty(),"Причина отбора"); LocalDate release=day(g.get("release_date"));
                if (d.get("release_from")!=null && release.isBefore(day(d.get("release_from"))) || d.get("release_to")!=null && release.isAfter(day(d.get("release_to")))) excluded.add(gid);
                else approved.put(gid,g);
            }
            Map<List<Object>,Snapshot> chosen=new LinkedHashMap<>(), reviews=new LinkedHashMap<>();
            for (Map<String,Object> row: index(d.get("observations")).values()) {
                String gid=str(row.get("game_id")), metric=str(row.get("metric")); Map<String,Object> ds=sources.get(str(row.get("dataset_id")));
                require(games.containsKey(gid) && ds!=null,"Ссылка наблюдения"); Instant observed=time(row.get("observed_at")), obtained=time(ds.get("obtained_at"));
                require(!observed.isAfter(obtained) && List.of("price","ccu","sales","revenue").contains(metric),"Наблюдение или показатель");
                require(row.containsKey("value"),"Нет значения наблюдения"); BigDecimal n=row.get("value")==null ? null : num(row.get("value")); boolean estimate=bool(row.getOrDefault("is_estimate",false));
                boolean period=List.of("sales","revenue").contains(metric);
                require(!"Gamalytic".equals(ds.get("source")) || !period || estimate,"Продажи Gamalytic — оценка");
                if (!approved.containsKey(gid) || observed.isAfter(cutoff) || obtained.isAfter(cutoff)) continue;
                if (List.of("price","revenue").contains(metric) && !Objects.equals(row.get("currency"),d.get("currency"))) continue;
                if (metric.equals("price") && !Objects.equals(row.get("region"),d.get("region"))) continue;
                if (period) {
                    LocalDate release=day(games.get(gid).get("release_date")), end=release.plusDays(width-1);
                    if (end.isAfter(cutoffDay) || !release.toString().equals(row.get("period_start")) || !end.toString().equals(row.get("period_end"))) continue;
                } else if (observed.isBefore(cutoff.minus(Duration.ofDays(age))) || row.get("period_start")!=null || row.get("period_end")!=null) continue;
                latest(chosen,List.of(gid,ds.get("source"),metric,row.getOrDefault("method","v1")),new Snapshot(row,observed,obtained,Arrays.asList(n,estimate)));
            }
            BigDecimal low=num(d.get("price_min")), high=num(d.get("price_max")); require(low.compareTo(high)<=0,"Границы цены");
            for (String gid: new ArrayList<>(approved.keySet())) {
                Snapshot s=chosen.get(List.of(gid,d.get("price_source"),"price",d.getOrDefault("price_method","v1")));
                BigDecimal price=s==null ? null : (BigDecimal)list(s.payload).get(0);
                if (price==null || price.compareTo(low)<0 || price.compareTo(high)>0) { excluded.add(gid); approved.remove(gid); }
            }
            Map<List<Object>,List<BigDecimal>> groups=new LinkedHashMap<>(); Set<List<Object>> estimates=new HashSet<>(); List<Object> ids=new ArrayList<>();
            for (Object group: list(d.getOrDefault("groups",List.of()))) {
                List<Object> key=list(group); require(key.size()==3 && key.stream().allMatch(v->v instanceof String && !str(v).isEmpty()),"Группа показателей"); groups.put(key,new ArrayList<>());
            }
            chosen.forEach((key,s)->{
                if (!approved.containsKey(str(key.get(0)))) return;
                ids.add(s.row.get("id")); List<Object> group=key.subList(1,4), payload=list(s.payload); groups.computeIfAbsent(group,k->new ArrayList<>());
                if (payload.get(0)!=null) { groups.get(group).add((BigDecimal)payload.get(0)); if ((boolean)payload.get(1)) estimates.add(group); }
            });
            List<Object> stats=new ArrayList<>(), reviewStats=new ArrayList<>();
            groups.forEach((key,x)->{
                x.sort(Comparator.naturalOrder()); stats.add(map("source",key.get(0),"metric",key.get(1),"method",key.get(2),"n",x.size(),"eligible",approved.size(),
                    "coverage_percent",div(100L*x.size(),approved.size()),"state",x.isEmpty()?"no_data":"value","median",quantile(x,".5"),"q1",quantile(x,".25"),"q3",quantile(x,".75"),
                    "minimum",x.isEmpty()?null:x.get(0),"maximum",x.isEmpty()?null:x.get(x.size()-1),"is_estimate",estimates.contains(key)));
            });
            for (Map<String,Object> row: index(d.getOrDefault("reviews",List.of())).values()) {
                String gid=str(row.get("game_id")); Map<String,Object> ds=sources.get(str(row.get("dataset_id"))); require(games.containsKey(gid) && ds!=null,"Ссылка отзыва");
                Instant when=time(ds.get("obtained_at")); require(!time(row.get("published_at")).isAfter(when),"Дата отзыва"); Object topics=row.get("topics");
                require(topics==null || list(topics).stream().allMatch(t->t instanceof String && !str(t).isEmpty()),"Ручная разметка");
                if (approved.containsKey(gid) && !when.isAfter(cutoff)) latest(reviews,List.of(ds.get("source"),gid,row.get("external_id")),new Snapshot(row,when,when,Arrays.asList(str(row.get("text")),topics)));
            }
            Map<String,Integer> totals=new HashMap<>(), coded=new HashMap<>(); Map<String,Map<String,Integer>> counts=new HashMap<>();
            for (Snapshot s: reviews.values()) {
                String gid=str(s.row.get("game_id")); totals.merge(gid,1,Integer::sum);
                if (s.row.get("topics")!=null) {
                    coded.merge(gid,1,Integer::sum); Map<String,Integer> topics=counts.computeIfAbsent(gid,k->new HashMap<>());
                    new HashSet<>(list(s.row.get("topics"))).forEach(t->topics.merge(str(t),1,Integer::sum));
                }
            }
            for (String gid: approved.keySet()) {
                List<Object> topics=new ArrayList<>(); int n=coded.getOrDefault(gid,0);
                counts.getOrDefault(gid,Map.of()).entrySet().stream().sorted(Map.Entry.<String,Integer>comparingByValue().reversed().thenComparing(Map.Entry.comparingByKey()))
                    .forEach(e->topics.add(map("topic",e.getKey(),"count",e.getValue(),"percent",div(100L*e.getValue(),n))));
                reviewStats.add(map("game_id",gid,"state",n>0?"value":"no_data","available",totals.getOrDefault(gid,0),"coded",n,"topics",topics));
            }
            return map("competitors",new ArrayList<>(approved.keySet()),"excluded",excluded,"benchmarks",stats,"reviews",reviewStats,"observation_ids",ids);
        }
    }
    static class Json {
        final String text; int pos=0;
        Json(String text) { this.text=text; }
        char next() { require(pos<text.length(),"Неожиданный конец JSON"); return text.charAt(pos++); }
        char peek() { while (pos<text.length() && " \r\n\t".indexOf(text.charAt(pos))>=0) pos++; require(pos<text.length(),"Конец JSON"); return text.charAt(pos); }
        String string() {
            require(next()=='"',"Строка JSON"); StringBuilder s=new StringBuilder();
            for (char c=next(); c!='"'; c=next()) {
                require(c>=32,"Управляющий символ JSON");
                if (c=='\\') { c=next(); int k="\"\\/bfnrt".indexOf(c); if (k>=0) c="\"\\/\b\f\n\r\t".charAt(k);
                    else { require(c=='u' && pos+4<=text.length(),"Escape JSON"); c=(char)Integer.parseInt(text.substring(pos,pos+4),16); pos+=4; } }
                s.append(c);
            }
            return s.toString();
        }
        Object read() {
            char c=peek(); if (c=='"') return string();
            if (c=='{' || c=='[') {
                pos++; Map<String,Object> m=new LinkedHashMap<>(); List<Object> a=new ArrayList<>(); char close=c=='{'?'}':']';
                if (peek()!=close) while (true) {
                    if (c=='{') { peek(); String key=string(); require(peek()==':',"Двоеточие JSON"); pos++; require(!m.containsKey(key),"Повтор поля JSON"); m.put(key,read()); } else a.add(read());
                    char separator=peek(); if (separator==close) break; require(next()==',',"Запятая JSON");
                }
                pos++; return c=='{'?m:a;
            }
            Matcher token=Pattern.compile("true|false|null|-?(?:0|[1-9][0-9]*)(?:\\.[0-9]+)?(?:[eE][+-]?[0-9]+)?").matcher(text).region(pos,text.length());
            require(token.lookingAt(),"Значение JSON"); String s=token.group(); pos=token.end();
            return s.equals("null")?null:s.equals("true")?true:s.equals("false")?false:s.matches("-?[0-9]+")?new BigInteger(s):new BigDecimal(s);
        }
        static String write(Object x) {
            if (x==null || x instanceof Number || x instanceof Boolean) return String.valueOf(x);
            if (x instanceof Map) { List<String> parts=new ArrayList<>(); obj(x).forEach((k,v)->parts.add(write(k)+":"+write(v))); return "{"+String.join(",",parts)+"}"; }
            if (x instanceof List) { List<String> parts=new ArrayList<>(); for (Object v:list(x)) parts.add(write(v)); return "["+String.join(",",parts)+"]"; }
            StringBuilder s=new StringBuilder("\""); for (char c:str(x).toCharArray()) { if (c=='"' || c=='\\') s.append('\\'); s.append(c<32?String.format("\\u%04x",(int)c):c); } return s.append('"').toString();
        }
    }
    public static void main(String[] args) {
        try {
            require(args.length==3 && List.of("market","product").contains(args[0]),"java Analytics market|product вход.json отчёт.json");
            Path output=Path.of(args[2]); require(!Files.exists(output),"Выходной файл существует"); byte[] raw=Files.readAllBytes(Path.of(args[1]));
            Json json=new Json(new String(raw,StandardCharsets.UTF_8).replaceFirst("^\uFEFF","")); Map<String,Object> d=obj(json.read());
            require(json.text.substring(json.pos).trim().isEmpty(),"Лишние данные JSON"); Analysis analysis=args[0].equals("market")?new Market(d):new Product(d);
            StringBuilder hash=new StringBuilder(); for (byte b:MessageDigest.getInstance("SHA-256").digest(raw)) hash.append(String.format("%02x",b));
            Map<String,Object> report=map("analysis_id",d.get("analysis_id"),"kind",args[0],"status","draft","result",analysis.run(),"input_sha256",hash.toString(),"input_snapshot",d);
            Files.write(output,Json.write(report).getBytes(StandardCharsets.UTF_8),StandardOpenOption.CREATE_NEW); System.out.println("Черновик сохранён: "+output);
        } catch (Exception e) { System.err.println("Ошибка: "+e.getMessage()); System.exit(1); }
    }
}
