package cz.loschmidt.openbis.llpybis;

import java.io.File;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Entry point: {@code Main <api-jar> <output-dir> [extra-classpath-entry...]}
 *
 * <p>The extra classpath entries take precedence over the jar. The build uses this to prepend the
 * API interfaces recompiled with {@code -parameters}, since the published jar carries no parameter
 * names and reflection would otherwise yield {@code arg0}, {@code arg1}, ….
 */
public class Main
{
    private static final String AS_API = "ch.ethz.sis.openbis.generic.asapi.v3.IApplicationServerApi";

    private static final String DSS_API = "ch.ethz.sis.openbis.generic.dssapi.v3.IDataStoreServerApi";

    /**
     * Bodies whose shape the generator does not recognise. These are genuinely bespoke methods
     * (typed property accessors, Spreadsheet cells) that the compat layer hand-writes. The budget
     * exists so a *new* unrecognised shape fails the build instead of being silently dropped.
     */
    private static final int UNKNOWN_BODY_BUDGET = 200;

    public static void main(String[] args) throws Exception
    {
        if (args.length < 3)
        {
            System.err.println("usage: Main <api-jar> <output-dir> <api-source-root> [extra-classpath...]");
            System.exit(2);
        }
        File jar = new File(args[0]);
        Path out = Paths.get(args[1]);
        Path apiSource = Paths.get(args[2]);
        List<File> extra = new ArrayList<>();
        for (int i = 3; i < args.length; i++)
        {
            extra.add(new File(args[i]));
        }

        System.err.println("llpybis generator");
        System.err.println("  jar: " + jar);

        Reflector r = new Reflector(jar, extra);
        Map<String, TypeModel> types = r.reflectTypes();
        List<MethodModel> as = r.reflectFacade(AS_API);
        List<MethodModel> dss = r.reflectFacade(DSS_API);

        long withFields = types.values().stream().filter(t -> !t.fields.isEmpty()).count();
        long enums = types.values().stream().filter(t -> !t.enumConstants.isEmpty()).count();
        System.err.println("  DTOs: " + types.size() + " (" + withFields + " with fields, " + enums + " enums)");
        System.err.println("  AS methods: " + as.size() + ", DSS methods: " + dss.size());

        if (as.isEmpty() || types.size() < 500)
        {
            throw new IllegalStateException("implausibly small reflection result - wrong jar?");
        }
        boolean named = as.stream().anyMatch(m -> m.paramNames.stream().anyMatch(n -> n.equals("sessionToken")));
        if (!named)
        {
            throw new IllegalStateException(
                    "parameter names missing - recompile the API interfaces with -parameters");
        }

        // Behaviour comes from the Java bodies, not from method names: see BodyAnalyzer.
        Path dtoRoot = apiSource.resolve("ch/ethz/sis/openbis/generic/asapi/v3/dto");
        BodyAnalyzer analyzer = new BodyAnalyzer(dtoRoot);
        int unknown = analyzer.unknownMethods().size();
        System.err.println("  method bodies: " + analyzer.size() + " analysed, " + unknown
                + " of unrecognised shape");
        if (analyzer.size() < 2000)
        {
            throw new IllegalStateException("implausibly few method bodies parsed from " + dtoRoot);
        }
        if (unknown > UNKNOWN_BODY_BUDGET)
        {
            System.err.println("  unrecognised shapes (first 20):");
            analyzer.unknownMethods().stream().limit(20)
                    .forEach(u -> System.err.println("    " + u));
            throw new IllegalStateException(
                    "too many unrecognised method bodies: " + unknown + " > " + UNKNOWN_BODY_BUDGET
                            + ". Teach BodyAnalyzer the new shape rather than guessing at it.");
        }

        Emitter e = new Emitter(out, types, analyzer);
        e.emitTypeTable();
        e.emitDtos();
        e.emitFacade(as, dss);
        System.err.println("done -> " + out);
    }
}
