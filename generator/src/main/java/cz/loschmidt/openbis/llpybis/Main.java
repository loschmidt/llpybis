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

        Path searchPackage = apiSource.resolve(
                "ch/ethz/sis/openbis/generic/asapi/v3/dto/common/search");
        Map<String, Map<String, String>> criterionValues = CriterionValues.parse(searchPackage);
        System.err.println("  criterion value classes: " + criterionValues.size() + " base types");
        if (criterionValues.isEmpty())
        {
            throw new IllegalStateException("no that*-to-value mappings parsed from " + searchPackage);
        }

        Emitter e = new Emitter(out, types, criterionValues);
        e.emitTypeTable();
        e.emitDtos();
        e.emitFacade(as, dss);
        System.err.println("done -> " + out);
    }
}
