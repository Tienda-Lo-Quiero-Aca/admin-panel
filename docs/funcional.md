# Guía funcional

Qué se puede hacer en cada sección del panel, con qué límites y quién puede hacerlo.

← [Volver al inicio](../README.md)

**Contenido**

1. [Cómo se navega](#cómo-se-navega)
2. [MercadoLibre](#mercadolibre)
3. [Automeli](#automeli)
4. [Retailers](#retailers)
5. [Administración](#administración)
6. [Configuración](#configuración)
7. [Qué puede hacer cada perfil](#qué-puede-hacer-cada-perfil)

---

## Cómo se navega

**Ingreso.** Con email y contraseña. Desde un navegador donde ya entraste, el panel te ofrece **Seguir como** con tu nombre, y solo pedís la contraseña; con la ✕ se olvida ese usuario en ese navegador. El ojo muestra la contraseña y, si está activado Bloq Mayús, aparece un aviso. **¿La olvidaste?** manda un email para elegir una nueva; si no llega, un administrador la cambia desde Usuarios y permisos. Nadie puede crearse una cuenta desde el ingreso: los usuarios los da de alta un administrador.

**Mi cuenta.** Se abre tocando tu inicial al lado de actualizar, en el inicio, o tu nombre abajo del menú. Ahí se activa la **verificación en dos pasos**: además de la contraseña, al ingresar se pide un código de 6 números de una app de autenticación (Google Authenticator, Microsoft Authenticator, 1Password). Para activarla se confirma la contraseña, se escanea el QR con la app y se escribe el primer código. Al ingresar se puede marcar **No volver a pedirlo en este dispositivo**; desde Mi cuenta se vuelve a pedir en todos. Desactivarla también pide la contraseña.

El panel tiene tres áreas: **Comercial** (MercadoLibre, Actualizador, Automeli y Retailers), **Administración** (facturación en Xubio) y **Configuración** (usuarios y parámetros). Todo se recorre desde el menú de la izquierda. La pantalla abierta se ve como una pestaña unida al contenido. Al entrar se despliega solo el módulo en el que estás; los demás se abren con un clic. Abajo, en **Otras áreas**, se pasa directo de un área a otra sin volver al inicio.

**Dashboard inicial.** Muestra seis resúmenes. Cinco traen lo de hoy, el total de 7 días y un gráfico por día (al señalar una barra, el número grande pasa a ser el de ese día). Cada tarjeta abre su sección.

| Resumen | Qué cuenta |
|---|---|
| **Actualizaciones de premium** | Los cambios que envió el Actualizador. Mientras está en modo simulación, cuenta los simulados y lo aclara. |
| **Órdenes de Frávega** | Las órdenes por fecha de compra, incluidas las canceladas. |
| **Publicaciones nuevas en Frávega** | Las que quedaron publicadas, en el día en que se lanzó la tanda desde el Publicador. |
| **Facturas emitidas** | Las facturas de Xubio por fecha de comprobante, incluidas las licuadas. Salen de la copia de Madre, que puede tardar en actualizarse. |
| **Fallas al actualizar en Mercado Libre** | Las publicaciones que el Actualizador intentó actualizar sin éxito en las últimas 24 horas, con una barra por hora, y cuántas **siguen sin actualizarse**: no hubo un resultado bueno después de la falla, y ya agotó los reintentos o pasaron 10 minutos. El resto se recuperó solo al reintentar. Sale de los logs de Datadog. |
| **Licuadas emitidas** | Las facturas con entrega en el día emitidas desde el panel: en lote (con CAE y envío a Mercado Libre) o de a una. |

Mientras haya publicaciones que siguen sin actualizarse, arriba de todo aparece un **aviso** con cuántas son y un botón a Auditoría, ya filtrada. Es aparte de la alerta que sale en cualquier pantalla, que avisa solo cuando se agotan los reintentos.

Los números se actualizan solos cada 5 minutos, o al tocar el botón ↻. Si un servicio falla, su tarjeta sigue mostrando el último dato y aclara de qué hora es; si todavía no había ninguno, dice "Sin datos".

Abajo, **Claude** muestra las sesiones abiertas (hasta seis, las más recientes primero) y permite cortarlas. Cada uno ve las suyas; un administrador, las de todos.

**Tablero de Comercial.** Todas las secciones del área agrupadas por módulo, con lo que hace cada una. Auditoría, Orders y Seguimiento muestran además su número de hoy y los últimos 7 días. MercadoLibre y Automeli tienen el mismo tablero, solo con sus secciones.

- **Contraer el menú.** El botón « del pie lo reduce a una columna de íconos, para ganar ancho. Se recuerda en ese navegador.
- **Favoritos.** Cada sección tiene una estrella al lado. Las marcadas aparecen como accesos directos en el **Dashboard inicial**. Son personales: cada usuario tiene los suyos.
- **Avisos.** Lo que pasa después de una acción aparece arriba a la derecha: verde cuando salió bien, ámbar para algo a revisar, rojo para un error. Los errores quedan más tiempo en pantalla y se frenan si pasás el mouse por encima.

> El panel no guarda el catálogo ni las órdenes: los consulta en el momento a los servicios internos (Madre, Catalog Sync, Invoice, etc.). Si uno de esos servicios está caído, la sección que depende de él avisa "No se pudo conectar con… parece estar caído" a los pocos segundos, y el resto del panel sigue funcionando.

---

## MercadoLibre

### Catálogo de productos

Todas las publicaciones de la cuenta de Mercado Libre, con su rendimiento: precio, stock, facturación, órdenes, unidades vendidas, visitas y conversión.

**Vistas de un clic:** Más facturan · Vendían, sin stock · Últimas unidades · Visitas sin ventas · Convierten bien · Nuevas (publicadas en los últimos 7 días). Cualquier combinación de filtros y orden se puede sumar con **Guardar esta vista**; cada usuario ve solo las suyas (hasta 20).

**Buscador:** título, SKU, marca, un MLA o el link de la publicación. Con un MLA o un link va directo a esa publicación. La tecla `/` lleva al buscador.

**Filtros:** estado, marca, categoría, dominio, condición, tipo de publicación, moneda, SKU exacto o su comienzo, con o sin visitas, con o sin órdenes, mínimos y máximos de precio, stock y rendimiento, y fechas de publicación y de venta. Se ordena desde el selector o tocando el título de una columna.

**Lista:** en tarjetas o en tabla. En la tabla se eligen las columnas, y el navegador recuerda la elección. Se puede escribir el número de página para saltar.

**Detalle:** al tocar **Detalles** (o el título, en la tabla) se abre un panel con los datos completos, el historial de visitas, las otras publicaciones del mismo SKU y un aviso si el precio o el estado cambiaron después de armarse la lista. Se pasa de una a otra con las flechas del teclado y se cierra con Esc.

**Selección:** con Shift se marca un rango. Lo elegido se mantiene al cambiar de página o de filtro. Se puede copiar los MLA o los SKU, llevarlos a [Pricing](#pricing), guardarlos en una carpeta o eliminarlos.

**Qué tan al día está:** los números de rendimiento se recalculan cada 30 minutos en Catalog Sync. El panel guarda cada búsqueda 10 minutos y la comparte entre usuarios; arriba dice hace cuánto se actualizó, y tocándolo se vuelve a pedir. La lista aparece primero y el total de publicaciones puede llegar unos segundos después.

Con un filtro aplicado se puede:

| Acción | Qué hace | Límite |
|---|---|---|
| **Guardar en carpeta** | Guarda las publicaciones marcadas en una carpeta de [Selecciones](#selecciones). | — |
| **Guardar todo el filtro** | Guarda en una carpeta todo lo que devuelve el filtro, no solo la página visible. Corre en segundo plano y se puede cancelar. | 500.000 publicaciones |
| **Exportar a Excel** | Descarga el resultado del filtro sin pasar por una carpeta. Se eligen las columnas y en cuántas partes iguales dividirlo; llega un ZIP con un Excel por parte. | Hasta 20 partes |

La exportación corre en segundo plano: podés seguir usando el panel y volver a buscarla. Solo puede haber una exportación en curso por usuario, y el archivo queda disponible 7 días.

**Columnas exportables:** MLA, título, SKU, marca, estado, condición, tipo de publicación, precio, moneda, stock, facturación, órdenes, unidades vendidas, visitas, conversión de órdenes y de unidades, categoría, dominio, link, fecha de creación, última actualización, ventas de catálogo, ticket promedio, primera y última orden.

### Selecciones

Carpetas de publicaciones guardadas desde el catálogo o importadas desde un archivo. Sirven como punto de partida para otras secciones; por ejemplo, Pricing procesa una selección completa.

- **Importar MLAs desde un archivo.** Un CSV o Excel con una columna llamada **MLA** (se lee la primera hoja), de hasta 20 MB. El panel crea la carpeta y completa cada MLA con sus datos del catálogo. Al terminar muestra cuántos se agregaron, cuántos no se encontraron y cuántos eran inválidos. El proceso se puede **cancelar** y, si falló o se canceló, **reintentar** desde donde quedó.
- **Descargar CSV** con las columnas que elijas: básicas o todas.
- **Eliminar una carpeta** borra también sus publicaciones guardadas. Solo puede hacerlo quien la creó o un administrador del panel.

### Eliminador

Da de baja publicaciones de Mercado Libre en lote.

1. Cargás los MLAs a mano (uno por línea o separados por coma) o desde un CSV. El panel toma cualquier valor con formato `MLA` seguido de números y descarta el resto.
2. Escribís el **motivo del lote**, que es obligatorio y queda en el historial para auditoría, e indicás la **app key** de la aplicación de Mercado Libre con la que se eliminan.
3. Confirmás. Las publicaciones se envían en tandas de 1.000.

El **historial** guarda cada lote con quién lo ejecutó, el motivo y el resultado de cada MLA (eliminado o fallido, con el detalle). El motivo se puede editar después. Eliminar una publicación **no se puede deshacer**.

### Pricing

Calcula rentabilidad y **precio sugerido** de publicaciones de Mercado Libre. Hay tres formas de cargarlas:

| Forma | Qué se carga | Límite |
|---|---|---|
| **Selección completa** | Todas las publicaciones de una carpeta de Selecciones. Se procesa en lotes en segundo plano y termina en un **Excel consolidado**. | El tamaño de la carpeta |
| **CSV** | Columnas `mla`, `sku`, `tipo_publicacion`, `precio` y `categoria`. | 5.000 filas |
| **Carga manual** | Las mismas columnas, pegadas como CSV con encabezados o como lista JSON. | 5.000 filas |

Cada fila necesita MLA, categoría, tipo de publicación, SKU y precio de venta; si falta alguno, el panel indica qué filas lo tienen incompleto. Con **Por MLA** alcanza con pegar los MLA (o los links): el resto sale de Catalog Sync, y un precio al lado del MLA se usa para simular.

**Variables del cálculo.** Arriba a la derecha se ven el dólar que usa el cálculo y la ganancia objetivo. **Variables del cálculo** despliega todo lo que price-api toma hoy: dólar TLQ y AMCO (con el MEP y el oficial de los que salen), cuándo se cotizó, ganancia objetivo, impuestos, costos fijos, courier, importación y la comisión de los otros canales. Si la cotización venció porque CriptoYa no responde, aparece un aviso. Es solo para ver: los valores se cambian en price-api.

**Resultado.** Arriba, la ganancia total, el margen sobre ventas (pesa más lo que más se vende), cuántas publicaciones conviene subir o tienen margen para bajar según el precio sugerido, y qué parte se pudo calcular. Una barra reparte las publicaciones en *margen sano* (15 % o más), *margen bajo*, *con pérdida*, *no calculadas*, *sin costo*, *errores* y *pendientes*; tocar una franja filtra la tabla. Cada fila muestra el margen con una barrita y el precio sugerido con cuánto se aleja del actual.

**No calculadas.** price-api responde en cero cuando le falta un dato: el SKU en madre, los impuestos de la categoría o la comisión de MercadoLibre. Esas filas se muestran aparte (antes se contaban como "sin costo") con el motivo que informa price-api (SKU que no está en madre, categoría sin impuestos, sin comisión de MercadoLibre o SKU sin categoría), y el resumen cuenta cuántas hay por motivo. Si todas fallan solo por la comisión, el panel avisa que suele ser la conexión entre price-api y MercadoLibre y no los productos. En el Excel figuran como *No calculado* con el motivo y **Reintentar** las vuelve a mandar junto con las de error, sin repetir las que salieron bien.

**Detalle de una fila.** Al abrirla se ve cómo se compone el precio, con cada costo como barra contra el precio de venta, y **Probar otro precio**: calcula al instante margen y ganancia con otro precio (o el sugerido, −5 %, +5 %, +10 %) sin guardar nada.

**Copiar.** Copia los MLA, los MLA con su precio sugerido o una tabla para planilla, de todas las filas del filtro actual (hasta 5.000). El resultado completo se descarga en Excel. Cuando un proceso termina, el panel lo avisa aunque estés en otra sección (lo revisa cada 30 segundos).

Cada usuario ve sus propios procesos; un administrador del panel ve los de todos.

### Central de Promociones

La participación de las publicaciones en promociones de Mercado Libre, según la Central de Promociones (CPE).

| Pestaña | Qué muestra |
|---|---|
| **Central** | Cuántos MLAs y SKUs están alcanzados por cada tipo de promoción (SMART, DEAL, PRE_NEGOTIATED), con descarga en Excel, y el listado de promociones con estado, precios, rentabilidad y vigencia. |
| **Catálogo** | Las campañas disponibles y cuántos candidatos tiene cada una. |
| **Órdenes y aporte ML** | Cuánto aportó Mercado Libre en las ventas, por fecha y orden por orden. |
| **Acciones** | Procesos manuales de la central. **Solo administradores del panel.** |
| **Datadog** | Accesos a los logs en vivo de la central. |

Las **acciones** disponibles son:

| Acción | Qué hace |
|---|---|
| Sincronizar campañas | Trae de Mercado Libre el estado y los datos de las promociones. |
| Scheduler de activación | Activa las promociones que cumplen las reglas económicas. |
| Scheduler de desactivación | Saca de las promociones las publicaciones que ya no cumplen los criterios. |
| Reintentar desactivaciones fallidas | Reintenta las que quedaron con la desactivación fallida. |
| Sincronizar una campaña puntual | Actualiza una sola promoción, por su `promotionId`. |

Las acciones se ejecutan en segundo plano, así que la pantalla no se bloquea mientras la central procesa. Cada ejecución queda en el **historial**, con quién la pidió y el resultado.

### Monitor

Qué está procesando Catalog Sync en este momento, que es de donde salen el Catálogo y las Selecciones. Es solo de lectura y se actualiza sola cada 15 segundos mientras la pestaña está a la vista.

El título resume lo más importante que está pasando: si algo no avanza, si falta memoria, si hay una cola en pausa, si las notificaciones vienen atrasadas o si está todo en orden. El borde del botón de actualizar se va llenando hasta la próxima consulta.

**El mapa** muestra las dos colas que existen. Cada una atiende por orden de llegada:

| Cola | Qué la alimenta | Qué procesa |
|---|---|---|
| **Notificaciones** | Mercado Libre avisa cada vez que cambia una publicación, un precio o una oferta. | Vuelve a pedir la publicación y guarda precio, stock, estado y detalle. Si tiene ventas, pide sus órdenes en la otra cola. |
| **Cargas** | Las pasadas programadas (visitas, todos los días a las 03:00; catálogo, domingos a las 02:00) y los pedidos de órdenes. | Catálogo, visitas y órdenes. Comparten la cola: si una tiene mucho, las otras esperan. |

**Los cuatro procesos** (Notificaciones, Catálogo, Visitas y Órdenes) se eligen tocando su tarjeta. Debajo aparece el paso a paso con los números en vivo, lo que está en curso, lo terminado por hora y las últimas fallas. Las fallas repetidas se agrupan y se explican; el mensaje original está en **Ver detalle técnico**.

| Estado | Qué quiere decir |
|---|---|
| **Procesando** | Hay trabajos de ese proceso en curso. |
| **Espera su turno** | Tiene trabajo, pero la cola está atendiendo otro proceso. |
| **Atrasada** | La notificación más vieja espera hace más de 6 horas, la cola tarda más de un día en ponerse al día, o entra más de lo que sale. |
| **En pausa** | La cola se frenó a propósito: lo que entra se acumula. |
| **Sin avance** | Hay trabajo en espera y no se terminó nada en los últimos 5 minutos. |
| **Sin detalle** | Hay más de 200.000 trabajos en espera y Catalog Sync no los separa por proceso. |

Una **tanda** es un grupo de publicaciones que se procesan juntas: 20 en catálogo y hasta 100 en visitas. Un "—" significa que el dato todavía no se puede calcular, no que sea cero. El mapa avisa cuando la memoria de las colas (Redis) pasa el 80%. Las horas son de Argentina.

---

## Actualizador

El Actualizador mantiene las publicaciones **premium** de Mercado Libre a partir de sus **clásicas**: cuando cambia una clásica, copia el stock y el estado a su premium y le calcula el precio. Es un servicio aparte (update-catalog-meli); desde el panel se configura y se revisa.

### Variables de Pricing

Los porcentajes que se suman al precio de la clásica para obtener el de la premium. Se suman entre sí: con 14,5 % y 6 %, una clásica de $ 100.000 da una premium de $ 120.500. Arriba se ve cómo se arma el precio de la premium, parte por parte, con el precio de clásica que escribas.

- **Cambiarlas.** Se agregan, editan o quitan en la lista, escribiendo el porcentaje o con el deslizador (que llega a 50 %), y nada se aplica hasta tocar **Guardar cambios**. Antes de guardar se ve de cuánto a cuánto pasa el recargo total. Solo puede hacerlo un administrador del panel.
- **Cuándo se aplican.** Al guardar se lanza solo el [recálculo](#recalcular-todas-las-premium) de todas las premium con las variables nuevas. Antes de guardar, el panel avisa lo que va a hacer. Si había un recálculo en curso, se cancela y arranca otro.
- **Sin variables.** El Actualizador suma un 18 % fijo. Al guardar la primera, ese 18 % deja de usarse: no se suma a lo cargado.
- **Clásica en promoción.** Se usa su precio de lista, sin el descuento. Las promociones no se modifican. Si la que está en promoción es la premium, se actualiza su precio de lista.
- **Precio exacto.** El de la premium queda con dos decimales, sin redondear a 999 o 000.
- **Últimos cambios.** Quién cambió cada variable, cuándo, y cómo quedó el recargo total. Solo registra lo que se cambia desde el panel.

### Ejecuciones manuales

Los procesos del Actualizador que se lanzan a mano, cada uno en su tarjeta con su estado, su avance y su botón. Por ahora hay uno: [recalcular todas las premium](#recalcular-todas-las-premium). Abajo se ve el recargo guardado y un acceso a Variables de Pricing, donde se cambia. Debajo de la tarjeta está el **registro de la última corrida**, que se trae de Datadog al abrirlo (no se actualiza solo, para no gastar consultas):

- **Eventos:** cuándo arrancó y desde dónde (el botón o Variables de Pricing), los cortes, las cancelaciones y cuándo terminó, con lo que revisó y por qué no cambió el resto. Un intento fallido de una página se muestra como aviso: se reintenta solo.
- **Cambios:** solo las premium que cambian, con el antes y el después de precio, stock o estado. Se leen de a 5 páginas de 500 clásicas; **Cargar más** sigue. "Enviado" es encolado para Mercado Libre, no confirmado.
- **Datadog** abre la misma búsqueda allá. Las corridas anteriores a la última no se muestran: el Actualizador guarda solo la última. Ver la pantalla es para todos los usuarios de Comercial; lanzar y cancelar, solo para administradores.

### Recalcular todas las premium

Está en **Ejecuciones manuales** y también en Variables de Pricing. Recorre todas las clásicas activas o pausadas y deja cada premium como corresponde: el precio con el recargo guardado, y el stock y el estado iguales a los de la clásica. Arranca al guardar las variables o con **Recalcular ahora**.

- **Antes de arrancar** el panel dice qué se va a hacer, con qué recargo y si es en modo simulación (no envía nada a Mercado Libre) o real.
- **Puede pausar o reactivar premium**, no solo cambiar precios.
- **Corre en segundo plano** y puede tardar horas. Se puede cerrar la pantalla; el avance se actualiza cada 10 segundos mientras está abierta.
- **Cancelar** frena lo que falta. Lo ya enviado no se deshace, y al volver a lanzarlo empieza desde el principio.
- **Un recálculo usa siempre el mismo recargo**, el del momento en que arrancó. Hay uno solo a la vez.
- **Si al guardar no arranca**, las variables quedan guardadas igual y el panel avisa: se lanza a mano. Si se guardó solo una parte de los cambios, no se lanza.
- Lanzarlo y cancelarlo es solo para administradores del panel.

### Auditoría

Qué hizo el Actualizador cada vez que cambió una clásica, según sus logs en Datadog. Se elige el período (1 hora, 24 horas o 7 días) y se puede buscar por SKU o MLA, de la clásica o de la premium.

| Resultado | Qué quiere decir |
|---|---|
| **Enviado** | El cambio se mandó a Mercado Libre. |
| **Simulado** | Se calculó el cambio pero no se mandó: el Actualizador está en modo simulación. |
| **Sin cambios** | No había nada para hacer, o no se podía. Al lado está el motivo, y se puede filtrar por él. |
| **Error** | Falló un intento. Cada aviso se reintenta hasta 5 veces, así que una misma publicación puede aparecer más de una vez. |

Hay una fila por premium: si un SKU tiene dos premium, la misma clásica aparece dos veces. Los motivos de **Sin cambios**:

| Motivo | Qué quiere decir |
|---|---|
| **Clásicas con precios distintos** | Las clásicas activas o pausadas del SKU no tienen el mismo precio de lista. No se tocó nada: hay que igualarlas a mano. Se ven los precios y las otras clásicas, con su enlace. |
| **Premium en revisión** · **inactiva** · **cerrada** | La premium existe pero está en ese estado, así que no se actualiza. |
| **Premium en otro estado** | La premium está en un estado que el Actualizador no sincroniza; al lado se ven cuáles. |
| **No tiene premium** | El SKU no tiene ninguna premium, en ningún estado. En los registros anteriores al 23/12/2026 a las 14:47 también incluía las premium en revisión, inactivas o cerradas, y se muestra como "No tiene premium activa ni pausada". |
| **La premium ya estaba igual** | No había nada para cambiar. |
| **Se procesó con otra clásica del SKU** | Solo en el recálculo de todas las premium: el SKU ya se resolvió con otra de sus clásicas. |

En el registro anterior al 23/12/2026 aparecen además dos motivos que ya no se usan: "El SKU tiene más de una clásica o premium" y "La clásica está en promoción". En la columna **Clásica**, si el precio de lista (sin promo) es distinto del que se muestra, aparece debajo.

En el recálculo, los resultados y los motivos cuentan **premium**, no clásicas: su suma puede no coincidir con las clásicas revisadas.

**Alerta de fallas.** Con el panel abierto, en cualquier sección, cada 5 minutos se revisa si alguna publicación quedó sin actualizar. Si hay, aparece una alerta arriba a la derecha y se queda hasta que la cierres (con la ✕ o arrastrándola a la derecha). Al tocarla se abre Auditoría con esa publicación.

- Solo avisa cuando se agotaron los reintentos. Los intentos que fallan y después salen bien no generan alerta.
- Mira las últimas 24 horas, así que también avisa de lo que falló con el panel cerrado. Si la publicación se procesó bien después, la alerta se va sola.
- Lo que cerrás no vuelve a aparecer en ese navegador. Cada usuario cierra las suyas.

La pantalla no se refresca sola, porque Datadog limita las consultas por hora: usá **Actualizar**. **Ver en Datadog** abre la misma búsqueda allá.

---

## Automeli

### Catálogo

Los productos de Automeli tal como los registra Madre: costos (costo total, precio scrapeado, envío e impuestos), stock, peso, estado en Amazon y en Mercado Libre, motivo de pausa y fechas de actualización. Arriba se ve cuándo se actualizó el catálogo por última vez.

Tiene filtros básicos y avanzados para cada uno de esos datos: valor exacto, mínimo o máximo, según el campo. Los productos se pueden guardar en una carpeta de Selecciones marcándolos de a uno, o con todo el filtro si devuelve hasta 10.000 productos.

### Selecciones

Las carpetas de Automeli. Se puede ver el detalle, **descargar un CSV con los MLAs** y eliminar la carpeta. Solo puede eliminarla quien la creó o un administrador del panel.

---

## Retailers

Retailers son los marketplaces fuera de Mercado Libre. Hoy el canal activo es **Fravega**.

### Marketplaces y Fravega

**Todos los marketplaces** muestra las tarjetas de los canales. La pantalla de **Fravega** tiene tres pestañas:

| Pestaña | Qué muestra |
|---|---|
| **Products** | Los productos publicados en Fravega: precio, stock, estado e imágenes, con filtro por estado. **Descargar pricing** baja un Excel con los SKUs del canal. |
| **Imports** | El historial de sincronizaciones del catálogo (productos, stock y precios): avance, lotes, procesados y fallidos. |
| **Status** | Cómo se reparten las publicaciones entre los distintos estados. |

### Catálogo

Busca un **seller SKU** y muestra cómo está en cada marketplace: SKU del canal, ID externo, precio, stock, estado y última actualización. Debajo está el listado completo, paginado.

### Órdenes

Las órdenes de todos los marketplaces, leídas de Madre.

- **Filtros:** búsqueda (orden, cliente, documento o TLQV), marketplace, rango de fechas y estado.
- **Estados:** Pendiente, Procesada en Floxu, Completada, Cancelada y Fallida.
- **Detalle:** al hacer clic en una orden se abre con todos sus datos: cliente, ítems, importes y el TLQV asociado.

### Publicador

Publica productos de Mercado Libre en Fravega. El recorrido es **Carpetas → Publicar → Seguimiento**, y **Logs** sirve para investigar casos puntuales.

```mermaid
flowchart LR
    A["Carpetas<br/>armar la selección"] --> B["Publicar<br/>lanzar el run"]
    B --> C["Seguimiento<br/>avance en vivo"]
    C -- "hay fallidas" --> D["Reintentar fallidas<br/>run nuevo"]
    D --> C
    C -.-> E["Logs<br/>detalle en Datadog"]
```

**Carpetas.** Cada carpeta agrupa los productos a publicar, identificados por **MLA y SKU**. Se cargan uno por uno o desde un Excel (columnas `MLA` y `SKU`), y hay una plantilla para bajar. La lista muestra cuántos productos tiene cada carpeta. Se pueden sacar productos de una carpeta o **eliminarla entera**: eso borra la carpeta y sus productos **de forma permanente**, y si tiene productos pide escribir su nombre para confirmar.

Al abrir una carpeta, el panel revisa si Catalog Sync tiene todos sus productos. Si faltan (suele pasar con publicaciones muy nuevas), aparece el aviso **productos sin datos**: se ven vacíos y pueden fallar al publicar. **Traer datos** los pide a Mercado Libre en el momento, de a 20, con avance y opción de detener. Hay que dejar la carpeta abierta hasta que termine; lo que ya llegó queda guardado. Si Mercado Libre no devuelve alguno, el aviso muestra cuáles. Un producto recién traído ya se puede publicar, aunque su detalle puede tardar hasta 30 minutos en verse al volver a entrar.

**Publicar.** Elegís la carpeta y el destino, que hoy es solo Fravega. El resumen muestra cuántas publicaciones se van a crear y una **duración mínima estimada**: Fravega procesa hasta 30 SKU por minuto, así que 1.000 SKU tardan al menos media hora. Con carpetas grandes, crear la publicación tarda unos segundos; el botón queda bloqueado mientras tanto para no lanzar dos.

**Seguimiento.** Abre el run recién lanzado (o el último) y lo actualiza solo cada 4 segundos mientras queda algo en curso. Muestra el avance y el resultado de cada SKU:

| Resultado | Qué significa |
|---|---|
| **Publicado** | Quedó en Fravega; se ve el ID que le asignó Fravega. |
| **Omitido** | No se publicó, pero **no es un error**: ya estaba publicado, no tenía stock, la publicación de Mercado Libre estaba pausada, etc. |
| **Fallido** | No se pudo publicar, por ejemplo por falta de un dato obligatorio. |
| **En curso** | En cola o publicándose. Si falla por algo temporal, se reintenta solo hasta 3 veces. |

Cada SKU trae el motivo en palabras ("Ya está publicado en Fravega", "No hay categoría equivalente en Fravega"), con el código y el paso donde se cortó. El catálogo de motivos está en [Mensajes y motivos](mensajes.md#motivos-de-publicación).

**Reintentar fallidas.** Cuando el run terminó y tiene fallidos, este botón crea un **run nuevo** solo con esos SKU. Descarta los que mientras tanto ya quedaron publicados, y el run original no cambia. Algunos van a volver a fallar si el motivo sigue igual (por ejemplo, si Fravega sigue sin categoría para ese producto).

**Logs.** Lista los runs recientes y abre Datadog ya filtrado por run, con todos los resultados o solo omitidos y fallidos. Se puede buscar cualquier run por su número. Datadog se abre con la sesión de cada uno.

### Avisos de órdenes en Teams

Cada 5 minutos, el panel revisa las órdenes nuevas de Fravega y publica un resumen en un canal de Microsoft Teams. Se configura en Ajustes: activar o no, el webhook del canal, el período a mirar (últimas 24, 48 o 72 horas), qué estados avisar y cuántas órdenes entran por mensaje (20 por defecto). Una orden ya avisada no se repite.

---

## Administración

Facturación de las ventas (TLQV) en Xubio. El panel no factura por su cuenta: le pide cada operación a **Invoice API** y muestra el resultado. Cómo decide Invoice API si una venta se factura está en su propia documentación.

| Sección | Para qué |
|---|---|
| [Clientes](#clientes) | Dar de alta en Xubio a los compradores de una venta. |
| [Comprobantes](#comprobantes) | Consultar, exportar y respaldar en PDF lo que hay en Xubio. |
| [Facturación](#facturación) | Emitir facturas, de a una o en lote, y ver por qué no salieron. |
| [Notas de crédito](#notas-de-crédito) | Anular facturas emitidas. |
| [Claude](#claude) | Consultar y facturar desde el chat de Claude. |

### Clientes

- **Clientes con CUIT o CUIL.** Desde los códigos TLQV, pegados a mano o en un CSV con una columna `tlqv`, `codigo_tlqv`, `orden` o similar. Invoice API busca al comprador en Xubio y, si no existe, lo crea con sus datos fiscales. Hasta 2.000 códigos por lote.
- **Consumidor final con DNI.** Cuando AFIP/ARCA no tiene datos fiscales del comprador, la venta queda como *issue*. Desde **Clientes con issue** se crea como consumidor final con su DNI, nombre y email.
- **Registros.** Cada lote queda guardado con su resultado.

### Comprobantes

El espejo de los comprobantes de Xubio que mantiene Madre: facturas, notas de crédito y notas de débito.

- **Filtros:** número, cliente, orden de Mercado Libre, tipo y rango de fechas.
- **Exportar a Excel**, eligiendo las columnas (recomendadas o todas), hasta 20.000 filas.
- **PDF** de un comprobante, generado y guardado en el CDN.
- **Actualizar comprobantes** (en Acciones): vuelve a traer de Xubio los comprobantes de un rango de fechas. Ya corre solo de forma periódica en Invoice API; sirve para recargar un período puntual.

### Facturación

**Crear facturas**, de dos maneras:

| Modo | Qué hace |
|---|---|
| **Individual** | Un TLQV. **Simular** arma la factura y la muestra sin emitirla; **Crear en Xubio** la emite. |
| **Masiva** | Una lista de TLQV, pegada o desde un archivo. Se encolan en Invoice API y se procesan en segundo plano. También se pueden encolar solo como simulación. |

La **fecha del comprobante** puede ser hoy o hasta 10 días atrás.

- **Seguimiento de cola:** el avance de un lote y el resultado de cada TLQV. Mientras el lote está en curso se actualiza solo cada 5 segundos (se puede pausar).
- **Comprobantes fallidos:** las ventas que no se pudieron facturar, con el motivo. Se filtran por motivo y por estado (abierto, resuelto, ignorado). Los motivos están en [Mensajes y motivos](mensajes.md#facturación-en-xubio).

> Una factura emitida **queda sin CAE**: el CAE se pide a mano en Xubio.

### Notas de crédito

Anula facturas ya emitidas. **Solo administradores del panel.**

1. Cargás los TLQV (hasta 200 por lote) y **previsualizás**: el panel muestra qué nota de crédito saldría para cada uno, sin emitir nada.
2. Confirmás la emisión. Es una confirmación explícita, porque **anular no se deshace**.
3. Las que no se pudieron emitir aparecen en **Bloqueadas**, con el motivo.

> **El orden importa.** La nota sale **sin CAE**, y el CAE se pide a mano en Xubio. Para corregir una factura: **nota de crédito → pedir el CAE → recién ahí editar la ficha del cliente → facturar de nuevo**. Si editás la ficha antes de pedir el CAE, AFIP rechaza la nota.

### Claude

Conecta Claude con Administración. Cada persona entra con su usuario del panel y Claude trabaja con esos mismos permisos: lo que emite queda a su nombre.

**Para conectarlo:** copiá la dirección que muestra la pantalla, agregala en Claude como conector personalizado, entrá con tu usuario y tocá **Autorizar**.

| Qué se le puede pedir | Detalle |
|---|---|
| Consultar | Resumen del día y del mes, comprobantes, situación de una venta, ventas frenadas y su motivo, lotes, clientes con problemas. |
| Facturar | De a una o en lote, hasta 200 ventas. La factura queda en Xubio sin CAE. |
| Entrega en el día | Factura, CAE y envío al comprador. **No se deshace.** |
| Notas de crédito | Simularlas, cualquiera. Emitirlas, solo administradores. **No se deshace.** |
| Otros | PDF de una factura, alta de clientes y alta de un consumidor final. |

**Emitir va en dos pasos.** Claude primero simula y muestra qué ventas salen y cuáles no. Recién después puede emitir, y solo ventas que salieron listas en esa simulación. El panel lo controla: la simulación vence a los 30 minutos y sirve una sola vez.

> El panel garantiza que hubo una simulación, pero no puede saber si la persona la leyó. En Claude conviene dejar en "preguntar siempre" las herramientas que dicen **Emitir**.

- En los **lotes** de facturas y de notas de crédito, Invoice API no informa el importe de cada venta. Con una sola venta, y en entrega en el día, sí.
- Si se corta la comunicación mientras se emite, la venta queda en **Revisar en Xubio** y Claude no puede volver a pedirla por 24 horas, para no duplicar el comprobante.
- **Pedidos** muestra todo lo que se simuló y se emitió desde Claude. **Conexiones** permite cortar el acceso en el acto. Cada uno ve lo suyo; un administrador, lo de todos.

---

## Configuración

### Usuarios y permisos

Alta y edición de los accesos al panel, sin depender del correo: la contraseña se define en la misma pantalla.

- **Permisos:** *Usuario comercial* o *Administrador del panel*.
- La contraseña tiene que tener al menos 8 caracteres.
- Un usuario se puede desactivar sin borrarlo.
- Nadie puede quitarse a sí mismo el permiso de administrador.
- Los que tienen la verificación en dos pasos llevan la marca **2 pasos**. Si alguien perdió el celular, al editarlo se le puede quitar (con la contraseña del administrador) y la vuelve a activar desde Mi cuenta.

Solo los administradores del panel ven esta sección.

### Ajustes

Las direcciones de los servicios internos, sus claves y los tiempos de espera. Se cargan en **Ajustes → Panel Interno**, y solo puede entrar un administrador de Odoo. El detalle de cada parámetro está en [Arquitectura y configuración](tecnico.md#configuración).

---

## Qué puede hacer cada perfil

| | Usuario comercial | Administrador del panel |
|---|---|---|
| Usar MercadoLibre, Actualizador, Automeli, Retailers y Administración | ✓ | ✓ |
| Ver procesos (Pricing, Selecciones, lotes de facturación) | Los propios | Los de todos |
| Eliminar carpetas de Selecciones | Las propias | Todas |
| Ejecutar acciones de la Central de Promociones | — | ✓ |
| Cambiar las Variables de Pricing del Actualizador | — | ✓ |
| Lanzar o cancelar el recálculo de las premium | — | ✓ |
| Emitir notas de crédito | — | ✓ |
| Conectar Claude y facturar desde el chat | ✓ | ✓ |
| Ver los pedidos y conexiones de Claude, y cortarlas | Los propios | Los de todos |
| Usuarios y permisos | — | ✓ |

Ajustes es aparte: requiere ser administrador de Odoo, no alcanza con administrador del panel.
