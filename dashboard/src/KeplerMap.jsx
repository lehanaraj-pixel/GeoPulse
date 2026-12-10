
import { useEffect, useMemo } from 'react'
import KeplerGl from '@kepler.gl/components'
import { addDataToMap } from '@kepler.gl/actions'
import { createStore, combineReducers, applyMiddleware, compose } from 'redux'
import { Provider, useDispatch } from 'react-redux'
import keplerGlReducer, { enhanceReduxMiddleware } from '@kepler.gl/reducers'
import '../node_modules/@kepler.gl/components/node_modules/mapbox-gl/dist/mapbox-gl.css'

const reducers = combineReducers({
  keplerGl: keplerGlReducer,
})

const store = createStore(
  reducers,
  {},
  compose(applyMiddleware(...enhanceReduxMiddleware())),
)

function KeplerMapContent({ data }) {
  const dispatch = useDispatch()

  useEffect(() => {
    dispatch(
      addDataToMap({
        datasets: {
          info: {
            id: 'geopulse',
            label: 'GeoPulse GPS Density',
          },
          data,
        },
        options: {
          centerMap: true,
          readOnly: false,
        },
      }),
    )
  }, [dispatch, data])

  return (
    <KeplerGl
      id="geopulse-map"
      width="100%"
      height={650}
      mapboxApiAccessToken={null}
      appName="GeoPulse"
      version="1.0"
    />
  )
}

function KeplerMap({ summary }) {
  const data = useMemo(() => {
    const rows = (summary?.density_grid?.cells || []).map((cell) => [
      Number(cell.latitude),
      Number(cell.longitude),
      Number(cell.pings),
      'GPS density',
    ])

    const stores = [
      summary?.stores?.store_a,
      summary?.stores?.store_b,
    ]

    stores.forEach((item, index) => {
      if (item) {
        rows.push([
          Number(item.latitude),
          Number(item.longitude),
          Number(item.catchment_pings),
          index === 0 ? 'Store A' : 'Store B',
        ])
      }
    })

    return {
      fields: [
        { name: 'latitude', format: '', type: 'real' },
        { name: 'longitude', format: '', type: 'real' },
        { name: 'pings', format: '', type: 'integer' },
        { name: 'category', format: '', type: 'string' },
      ],
      rows,
    }
  }, [summary])

  if (!summary) return null

  return (
    <div style={{ width: '100%', height: '650px', overflow: 'hidden' }}>
      <Provider store={store}>
        <KeplerMapContent data={data} />
      </Provider>
    </div>
  )
}

export default KeplerMap
